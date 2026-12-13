"""Optional LLM adapter that proposes a *platform modeling sequence*, not an IR.

Role change (the point of this module): the model is no longer asked to
"normalize" an IR document, which duplicated the deterministic decoder and was
judged by schema equality. Instead it is asked to plan, for one platform, a
draft neutral modeling sequence plus the topology decisions (which geometric
edge a fillet/chamfer refers to). Platform-native indices are exactly the thing
that must not be trusted blindly, so every draft is checked against geometry:

1. every step ID must exist in the deterministic neutral sequence (no invented
   features, no dropped operations);
2. locked numeric parameters are never taken from the model;
3. the draft is compiled to a platform script, executed, and compared to the
   deterministic script's geometry (volume / area / bbox / solid count);
4. only a passing draft replaces the deterministic one, otherwise it is
   discarded and the deterministic result stands.

The model returns JSON only; this module never executes model-generated Python
directly, and the platform compiler turns JSON into script text.
"""

import json
import os
import tempfile
import urllib.error
import urllib.request

from ..errors import IR4CADError, UnsupportedFeature
from ..schema import CADDocument

DRAFT_SCHEMA = {
    "type": "object",
    "required": ["platform", "steps", "topology"],
    "properties": {
        "platform": {"type": "string"},
        "rationale": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "kind"],
                "properties": {
                    "id": {"type": "string"},
                    "kind": {"type": "string"},
                    "profile": {"type": ["string", "null"]},
                    "target": {"type": ["string", "null"]},
                    "boolean": {"type": ["string", "null"]},
                    "forward": {"type": "number"},
                    "backward": {"type": "number"},
                    "axis": {"type": ["string", "null"]},
                    "angle": {"type": "number"},
                    "selection": {"type": ["object", "null"]},
                },
            },
        },
        "topology": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["step_id", "geometry"],
                "properties": {
                    "step_id": {"type": "string"},
                    "shape_id": {"type": "string"},
                    "geometry": {
                        "type": "object",
                        "required": ["kind"],
                        "properties": {
                            "kind": {"type": "string"},
                            "at": {"type": ["array", "null"]},
                            "normal": {"type": ["array", "null"]},
                            "center": {"type": ["array", "null"]},
                            "radius": {"type": ["number", "null"]},
                        },
                    },
                    "reason": {"type": "string"},
                },
            },
        },
        "unresolved": {"type": "array", "items": {"type": "object"}},
    },
}


class JSONModelClient:
    def __init__(self, *, base_url=None, model=None, api_key=None, timeout=90):
        self.base_url = (base_url or os.environ.get("IR4CAD_LLM_BASE_URL", "")).rstrip("/")
        self.model = model or os.environ.get("IR4CAD_LLM_MODEL")
        self.key = api_key or os.environ.get("IR4CAD_LLM_API_KEY")
        self.timeout = timeout
        if not self.base_url or not self.model or not self.key:
            raise IR4CADError("Set IR4CAD_LLM_BASE_URL, IR4CAD_LLM_MODEL and IR4CAD_LLM_API_KEY")
        if not self.base_url.startswith(("https://", "http://localhost:", "http://127.0.0.1:")):
            raise IR4CADError("LLM endpoint must use HTTPS or localhost HTTP")
        self.calls = []

    def ask_json(self, role, system, payload, schema):
        messages = [
            {"role": "system", "content": system + "\nJSON schema: " + json.dumps(schema)},
            {"role": "user", "content": json.dumps(payload)},
        ]
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": int(os.environ.get("IR4CAD_LLM_MAX_TOKENS", "8192")),
        }
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                raw = json.load(response)
        except urllib.error.HTTPError as exc:
            raise IR4CADError(f"LLM endpoint HTTP {exc.code}; check provider/model/settings") from None
        except (OSError, ValueError) as exc:
            raise IR4CADError(f"LLM request failed: {type(exc).__name__}") from None
        try:
            content = raw["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("message content must be text")
            if content.startswith("```"):
                content = content.lstrip("`").split("\n", 1)[1].rsplit("```", 1)[0]
            draft = json.loads(content)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise IR4CADError("LLM response is not a valid modeling-sequence draft") from exc
        self.calls.append({"role": role, "model": self.model, "usage": raw.get("usage", {})})
        return draft


SYSTEM = (
    "You are the platform modeling-sequence planner in IR4CAD. You do not rewrite IR geometry. "
    "Given a deterministic neutral modeling sequence and the encoded sketches, propose a draft "
    "modeling sequence for the requested platform. You may reorder independent features, merge "
    "co-planar cuts, and choose which geometric edge a fillet/chamfer should target, but every "
    "step ID must already exist in the deterministic sequence, no feature may be dropped, and any "
    "topology you name must be described geometrically (kind/at/normal/center/radius) plus an "
    "explicit sketch shape_id, never by a platform-native index. If you cannot decide a mapping, "
    "list it under 'unresolved' rather than guessing."
)


def validate_draft(draft, steps, doc):
    if not isinstance(draft, dict):
        raise IR4CADError("LLM draft is not a JSON object")
    if not isinstance(draft.get("steps"), list) or not draft["steps"]:
        raise IR4CADError("LLM draft has no modeling steps")
    known = {step.id for step in steps}
    required_features = {op.id for op in doc.operations}
    for entry in draft["steps"]:
        if entry.get("id") not in known:
            raise IR4CADError(f"LLM draft invented unknown step id {entry.get('id')!r}")
        if entry.get("id") not in required_features:
            raise IR4CADError(f"LLM draft used a step id that is not an operation: {entry.get('id')!r}")
    if not required_features <= {entry["id"] for entry in draft["steps"]}:
        raise IR4CADError("LLM draft dropped required features")
    for node in draft.get("topology", []):
        geometry = node.get("geometry") or {}
        if not geometry.get("kind"):
            raise IR4CADError("LLM topology node lacks a geometric kind")
        if any(key.startswith("index") for key in geometry):
            raise IR4CADError("LLM topology node used a platform index instead of geometry")
    return draft


def plan_sequence(client, baseline, deterministic_steps, platform):
    draft = client.ask_json(
        "platform modeling-sequence planner",
        SYSTEM,
        {
            "task": "Propose the modeling sequence for this platform.",
            "platform": platform,
            "deterministic_steps": [step.to_dict() for step in deterministic_steps],
            "encoded_source": baseline.model_dump(mode="json"),
        },
        DRAFT_SCHEMA,
    )
    return validate_draft(draft, deterministic_steps, baseline)


def guarded_generation(client, baseline, *, platforms=("cadquery",), multi_agent=False, tolerance=1e-3):
    """LLM -> draft plan -> compile-and-execute both -> adopt only on geometric equality."""
    from ..codegen.neutral import build_steps
    from ..metrics import compare_properties

    steps = build_steps(baseline)
    results, checks = {}, []
    accepted, rejected = [], []
    for platform in platforms:
        try:
            draft = plan_sequence(client, baseline, steps, platform)
            if multi_agent:
                review = client.ask_json(
                    "independent sequence reviewer",
                    SYSTEM,
                    {
                        "task": "Review this proposed sequence and return a corrected draft.",
                        "platform": platform,
                        "deterministic_steps": [step.to_dict() for step in steps],
                        "proposal": draft,
                    },
                    DRAFT_SCHEMA,
                )
                draft = validate_draft(review, steps, baseline)
            candidate_steps = _apply_plan(baseline, steps, draft)
            if platform not in ("cadquery", "freecad"):
                raise UnsupportedFeature(
                    f"geometric check of an LLM draft needs an executable backend; {platform} ships only a "
                    "script compiler, so draft adoption is disabled there"
                )
            with tempfile.TemporaryDirectory() as temp:
                reference = _run_with_steps(platform, baseline, steps, f"{temp}/reference")
                trial = _run_with_steps(platform, baseline, candidate_steps, f"{temp}/draft")
            comparison = compare_properties(trial, reference)
            passes = (
                comparison["volume_relative_error"] <= tolerance
                and comparison["bbox_relative_error"] <= tolerance
                and comparison["solid_count_match"]
            )
            if passes:
                results[platform] = candidate_steps
                accepted.append(platform)
                outcome = "adopted"
            else:
                rejected.append(platform)
                outcome = "rejected: geometry diverged from the deterministic sequence"
            checks.append({"platform": platform, "draft": draft, "comparison": comparison,
                           "passes": passes, "outcome": outcome})
        except (IR4CADError, UnsupportedFeature) as exc:
            rejected.append(platform)
            checks.append({"platform": platform, "error": str(exc), "passes": False,
                           "outcome": "rejected: draft failed validation"})
    return {
        "doc": baseline,
        "deterministic_steps": steps,
        "platforms": {platform: results[platform] for platform in results},
        "accepted": accepted,
        "rejected": rejected,
        "checks": checks,
        "note": "The LLM plans topology/reordering only; a draft that does not reproduce the deterministic "
                "geometry is discarded rather than trusted.",
    }


def _apply_plan(baseline: CADDocument, steps, draft):
    from ..codegen.neutral import step_from_plan

    plan_by_id = {entry["id"]: entry for entry in draft["steps"]}
    rebuilt = []
    for step in steps:
        entry = plan_by_id.get(step.id)
        if entry is None:
            raise IR4CADError(f"draft omitted step {step.id}")
        rebuilt.append(step_from_plan(step, entry, draft.get("topology", []), steps))
    return rebuilt


def _run_with_steps(platform, baseline, steps, output):
    """Compile the drafted steps for one platform, execute them, and measure geometry."""
    from pathlib import Path

    from ..codegen import verify
    from ..codegen.neutral import codegen_ir

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    block = codegen_ir(baseline, [platform], steps=steps)["platforms"][platform]
    if platform == "cadquery":
        script = output / "draft.cq.py"
        script.write_text(block["code"], encoding="utf-8")
        return verify._run_cadquery_script(script, output / "generated")
    script = output / "draft.FCMacro"
    script.write_text(block["code"], encoding="utf-8")
    return verify._run_freecad_macro(script, output / "generated")