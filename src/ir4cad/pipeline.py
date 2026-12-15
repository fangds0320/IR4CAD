"""Auditable reconstruction workflow. Deterministic stages are called modules,
not autonomous agents. Multi-agent mode makes two distinct LLM role calls.
"""

from itertools import combinations
from pathlib import Path
import platform
import sys
import time
from .schema import CADDocument
from .importers.whucad import import_whucad
from .backends.runner import run_backend
from .io import write_json, sha256
from .metrics import compare_properties, compare_meshes


def pipeline(
    source,
    output,
    *,
    backends=("cadquery",),
    mode="rule",
    prefix=False,
    encoding="quantized",
    scale=1.0,
    freecad_cmd=None,
    timeout=120,
    reference=None,
    mesh_samples=5000,
    seed=42,
):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    started = time.time()
    source = Path(source).resolve()
    events = []
    for name in ("summary.json", "llm_calls.json", "llm_plan_checks.json", "decoded.ir.json", "model.ir.json"):
        target = output / name
        if target != source:
            target.unlink(missing_ok=True)
    write_json(output / "input_status.json", {"status": "started"})
    try:
        if source.suffix.lower() == ".json":
            baseline = CADDocument.load(source)
            events.append({"stage": "input", "implementation": "validated IR loader"})
        elif source.suffix.lower() in (".step", ".stp"):
            from .importers.step_inverse import import_step_reverse
    
            baseline = import_step_reverse(source)
            events.append({"stage": "input", "implementation": "weak STEP/BREP inverse"})
        else:
            baseline = import_whucad(source, encoding=encoding, scale=scale, prefix=prefix)
            events.append({"stage": "input", "implementation": "WHUCAD deterministic decoder"})
    except Exception as exc:
        write_json(output / "input_status.json", {"status": "failed", "error": str(exc)})
        raise
    write_json(output / "input_status.json", {
        "status": "unresolved" if any(o.kind == "unresolved" for o in baseline.operations) else "decoded",
        "partial": baseline.partial,
    })
    baseline.save(output / "decoded.ir.json")
    doc = baseline
    llm_plan = None
    if mode != "rule":
        from .agents.llm import JSONModelClient, guarded_generation

        client = JSONModelClient()
        executable = [b for b in backends if b in ("cadquery", "freecad")]
        llm_plan = guarded_generation(
            client, baseline, platforms=executable or ["cadquery"],
            multi_agent=mode == "multi-agent", output=output / "plans",
            freecad_cmd=freecad_cmd, timeout=timeout,
        )
        write_json(output / "llm_calls.json", client.calls)
        write_json(output / "llm_plan_checks.json", llm_plan["checks"])
        events.extend({"stage": c["role"], "implementation": "LLM"} for c in client.calls)
        events.append({"stage": "llm_acceptance", "accepted": llm_plan["accepted"],
                       "rejected": llm_plan["rejected"]})
    doc.save(output / "model.ir.json")
    results = {}
    for backend in dict.fromkeys(backends):
        if llm_plan and backend in llm_plan["execution_results"]:
            results[backend] = llm_plan["execution_results"][backend]
        else:
            results[backend] = run_backend(
                doc, backend, output / backend, freecad_cmd=freecad_cmd, timeout=timeout
            )
            results[backend]["execution"] = "rule_fallback" if llm_plan else "direct_rule"
        events.append({"stage": "execute", "backend": backend, "status": results[backend]["status"]})
    comparisons = []
    evaluation_errors = []
    for left, right in combinations(results, 2):
        a, b = results[left], results[right]
        if "geometry" in a and "geometry" in b:
            comp = {
                "type": "cross_backend_consistency",
                "actual": left,
                "reference": right,
                **compare_properties(a["geometry"], b["geometry"]),
            }
            try:
                comp.update(compare_meshes(a["stl"], b["stl"], count=mesh_samples, seed=seed))
                comparisons.append(comp)
            except Exception as exc:
                evaluation_errors.append({"type": "cross_backend_consistency", "error": str(exc)})
    if reference:
        for backend, result in results.items():
            if "geometry" in result:
                try:
                    comp = {
                        "type": "external_reference",
                        "actual": backend,
                        **compare_meshes(result["stl"], reference, count=mesh_samples, seed=seed),
                    }
                    comparisons.append(comp)
                except Exception as exc:
                    evaluation_errors.append({"type": "external_reference", "actual": backend, "error": str(exc)})
    status = "ok" if results and all(x["status"] == "ok" for x in results.values()) else "incomplete"
    if doc.partial and results and all(x["status"] in ("ok", "partial") for x in results.values()):
        status = "partial"
    summary = {
        "model_id": doc.model_id,
        "source_path": str(source),
        "source_sha256": sha256(source),
        "mode": mode,
        "status": status,
        "partial": doc.partial,
        "started_at_unix": started,
        "seconds": time.time() - started,
        "backends": results,
        "comparisons": comparisons,
        "events": events,
        "warnings": doc.warnings,
        "ground_truth_evaluated": any(c["type"] == "external_reference" for c in comparisons),
        "evaluation_errors": evaluation_errors,
        "llm_sequence_plan": None if llm_plan is None else {
            "accepted": llm_plan["accepted"],
            "rejected": llm_plan["rejected"],
            "checks": llm_plan["checks"],
            "note": llm_plan["note"],
        },
        "settings": {"encoding": encoding, "scale": scale, "mesh_samples": mesh_samples, "seed": seed},
        "environment": {"python": sys.version, "platform": platform.platform()},
    }
    write_json(output / "summary.json", summary)
    return summary