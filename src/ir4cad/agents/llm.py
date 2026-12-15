"""Optional JSON-only planning, deterministic compilation and BREP-gated adoption.

The source IR remains authoritative. Candidates may reorder independent operations
or change an explicit geometric edge selector. This is not raw-sequence decoding
or a general topology recovery system. All artifacts are retained when output is set.
"""
import json
import math
import os
from pathlib import Path
import tempfile
import urllib.error
import urllib.request

from ..errors import IR4CADError

DRAFT_SCHEMA = {
    "type": "object", "required": ["steps"], "additionalProperties": False,
    "properties": {
        "platform": {"type": "string"}, "rationale": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "object", "required": ["id"],
                   "properties": {"id": {"type": "string"}, "selection": {"type": "object"}}}},
        "topology": {"type": "array"}, "unresolved": {"type": "array"},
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
    "Return JSON only. Preserve every step ID exactly once. You may reorder independent steps, "
    "but sketches and target solids must precede their consumers. Never merge or drop operations. "
    "All geometry, dimensions, boolean semantics, and outputs are locked. Prefer id-only entries "
    "for unchanged steps. For fillet/chamfer only, you may propose a selection using geometry "
    "(any/line/circle), axis (x/y/z or null), position (mm or null), tolerance and expected_count. "
    "Keep tolerance and expected_count unchanged. No native topology indices or sketch-edge "
    "guesses. If unable to preserve semantics, return a nonempty unresolved list. "
    "Your candidate will be executed and compared by properties and BREP symmetric difference "
    "in the source coordinate frame before adoption."
)


def validate_draft(draft, steps, doc):
    if not isinstance(draft, dict) or set(draft) - set(DRAFT_SCHEMA["properties"]):
        raise IR4CADError("LLM draft must be an object with known fields")
    entries = draft.get("steps")
    if not isinstance(entries, list) or not entries:
        raise IR4CADError("LLM draft has no modeling steps")
    if any(not isinstance(e, dict) or not isinstance(e.get("id"), str) for e in entries):
        raise IR4CADError("each draft step needs a string id")
    ids = [e["id"] for e in entries]
    if len(ids) != len(set(ids)) or set(ids) != {s.id for s in steps}:
        raise IR4CADError("LLM draft invented, duplicated or dropped required steps")
    if not isinstance(draft.get("unresolved", []), list) or draft.get("unresolved"):
        raise IR4CADError("LLM draft has unresolved decisions")
    nodes = draft.get("topology", [])
    if not isinstance(nodes, list):
        raise IR4CADError("topology must be a list")
    for node in nodes:
        if not isinstance(node, dict) or set(node) - {"step_id", "geometry", "reason"}:
            raise IR4CADError("topology requires an explicit step_id and geometric selector")
        if node.get("step_id") not in ids or not isinstance(node.get("geometry"), dict):
            raise IR4CADError("invalid topology target or geometry")
        if node["geometry"].get("kind") != "edge_selector":
            raise IR4CADError("topology kind must be edge_selector; native indices are not supported")
    def finite(value):
        if isinstance(value, float) and not math.isfinite(value):
            raise IR4CADError("nonfinite number in LLM draft")
        if isinstance(value, dict):
            for v in value.values():
                finite(v)
        elif isinstance(value, list):
            for v in value:
                finite(v)
    finite(draft)
    return draft


def plan_sequence(client, baseline, deterministic_steps, platform):
    draft = client.ask_json("platform modeling-sequence planner", SYSTEM,
                           {"platform": platform,
                            "deterministic_steps": [s.to_dict() for s in deterministic_steps],
                            "encoded_source": baseline.model_dump(mode="json")}, DRAFT_SCHEMA)
    validate_draft(draft, deterministic_steps, baseline)
    if draft.get("platform", platform) != platform:
        raise IR4CADError("LLM draft targets the wrong platform")
    return draft


def _apply_plan(baseline, steps, draft):
    from ..codegen.neutral import step_from_plan
    validate_draft(draft, steps, baseline)
    by_id = {s.id: s for s in steps}
    seen, rebuilt = set(), []
    for entry in draft["steps"]:
        step = by_id[entry["id"]]
        dependencies = [getattr(step, k, None) for k in ("sketch", "target")]
        if any(dep is not None and dep not in seen for dep in dependencies):
            raise IR4CADError(f"step {step.id} precedes a required sketch or target")
        rebuilt.append(step_from_plan(step, entry, draft.get("topology", []), steps))
        seen.add(step.id)
    return rebuilt


def guarded_generation(client, baseline, *, platforms=("cadquery",), multi_agent=False,
                       tolerance=1e-6, output=None, freecad_cmd=None, timeout=120):
    from ..backends.runner import run_backend
    from ..codegen.neutral import build_steps
    from ..codegen.verify import run_generated
    from ..io import write_json
    from ..metrics import compare_step_files, geometry_passes

    if output is None:
        with tempfile.TemporaryDirectory(prefix="ir4cad-plan-") as temp:
            return guarded_generation(client, baseline, platforms=platforms, multi_agent=multi_agent,
                                      tolerance=tolerance, output=temp, freecad_cmd=freecad_cmd, timeout=timeout)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    results, executions, checks = {}, {}, []
    accepted, rejected = [], []
    steps = []
    try:
        steps = build_steps(baseline)
    except Exception as exc:
        for platform in platforms:
            rejected.append(platform)
            checks.append({"platform": platform, "passes": False, "error": str(exc),
                           "outcome": "rejected: source cannot be compiled"})
    else:
        for platform in dict.fromkeys(platforms):
            folder = output / platform
            folder.mkdir(parents=True, exist_ok=True)
            draft = None
            try:
                if platform not in ("cadquery", "freecad"):
                    raise IR4CADError(f"unsupported executable platform {platform}")
                draft = plan_sequence(client, baseline, steps, platform)
                write_json(folder / "proposal.json", draft)
                if multi_agent:
                    draft = client.ask_json("independent sequence reviewer", SYSTEM,
                                            {"platform": platform, "proposal": draft,
                                             "deterministic_steps": [s.to_dict() for s in steps]}, DRAFT_SCHEMA)
                    validate_draft(draft, steps, baseline)
                    if draft.get("platform", platform) != platform:
                        raise IR4CADError("review draft targets the wrong platform")
                    write_json(folder / "reviewed_proposal.json", draft)
                candidate_steps = _apply_plan(baseline, steps, draft)
                reference = run_backend(baseline, platform, folder / "reference",
                                        freecad_cmd=freecad_cmd, timeout=timeout)
                trial = run_generated(baseline, platform, candidate_steps, folder / "candidate",
                                      freecad_cmd=freecad_cmd, timeout=timeout)
                if reference["status"] != "ok" or trial["status"] != "ok":
                    raise IR4CADError(f"cannot adopt candidate: reference={reference.get('error', reference['status'])}; "
                                     f"candidate={trial.get('error', trial['status'])}")
                comparison = compare_step_files(trial["step"], reference["step"])
                passes = geometry_passes(comparison, tolerance)
                if passes:
                    results[platform] = candidate_steps
                    trial["execution"] = "accepted_llm_plan"
                    write_json(folder / "candidate" / "backend_result.json", trial)
                    executions[platform] = trial
                    accepted.append(platform)
                else:
                    rejected.append(platform)
                check = {"platform": platform, "draft": draft, "comparison": comparison,
                         "tolerance": tolerance, "passes": passes,
                         "outcome": "adopted" if passes else "rejected: geometry diverged"}
            except Exception as exc:
                rejected.append(platform)
                check = {"platform": platform, "draft": draft, "error": str(exc),
                         "error_type": type(exc).__name__, "passes": False,
                         "outcome": "rejected: validation or execution failed"}
            checks.append(check)
            write_json(folder / "acceptance.json", check)
    write_json(output / "checks.json", checks)
    return {"doc": baseline, "deterministic_steps": steps, "platforms": results,
            "execution_results": executions, "accepted": accepted, "rejected": rejected,
            "checks": checks, "note": "Accepted generated artifacts are final outputs; rejected plans "
            "fall back to the direct rule backend. Source IR remains authoritative."}
