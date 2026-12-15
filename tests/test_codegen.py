import json
from pathlib import Path
import pytest
from ir4cad.schema import CADDocument
from ir4cad.codegen.neutral import build_steps, codegen_ir
from ir4cad.codegen.verify import verify_cadquery, verify_freecad, run_generated
from ir4cad.backends.runner import find_freecad
from ir4cad.errors import IR4CADError, UnsupportedFeature
from ir4cad.agents.llm import _apply_plan, guarded_generation, validate_draft

ROOT = Path(__file__).resolve().parents[1]
NAMES = ["block", "plate_hole", "ring", "tilted", "revolved_ring", "semicircle", "fillet", "chamfer"]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("backend", ["cadquery", "freecad"])
def test_generated_geometry_matches_direct(name, backend, tmp_path):
    if backend == "freecad" and not find_freecad():
        pytest.skip("FreeCAD unavailable")
    doc = CADDocument.load(ROOT / "examples" / f"{name}.ir.json")
    check = (verify_cadquery if backend == "cadquery" else verify_freecad)(doc, tmp_path)
    assert check["passes"], check
    assert check["status"] == "ok"
    assert check["generated"]["valid"]
    assert check["generated"]["symmetric_difference_relative_volume"] <= 1e-6


def block():
    return CADDocument.load(ROOT / "examples/block.ir.json")


def test_json_roundtrip_locked_parameters_and_aliases():
    doc = block()
    steps = build_steps(doc)
    draft = {"steps": json.loads(json.dumps([s.to_dict() for s in steps]))}
    assert [s.id for s in _apply_plan(doc, steps, draft)] == [s.id for s in steps]
    draft["steps"][-1]["profile"] = steps[-1].sketch
    assert _apply_plan(doc, steps, draft)
    draft["steps"][-1]["forward"] += 1
    with pytest.raises(IR4CADError, match="locked parameter"):
        _apply_plan(doc, steps, draft)


def test_plan_reorders_independent_operations_but_not_dependencies():
    raw = block().model_dump(mode="json")
    sk, ex = raw["operations"]
    sk2 = {**sk, "id": "second_sketch"}
    ex2 = {**ex, "id": "second", "profile": "second_sketch"}
    raw["operations"] += [sk2, ex2]
    raw["outputs"].append("second")
    doc = CADDocument.model_validate(raw)
    steps = build_steps(doc)
    order = ["second_sketch", "second", sk["id"], ex["id"]]
    draft = {"steps": [{"id": x} for x in order]}
    assert [s.id for s in _apply_plan(doc, steps, draft)] == order
    draft["steps"].reverse()
    with pytest.raises(IR4CADError, match="precedes"):
        _apply_plan(doc, steps, draft)


@pytest.mark.parametrize("bad", [None, [], {"steps": [None]}, {"steps": [{"id": "unknown"}]},
                                  {"steps": [{"id": "base"}, {"id": "base"}]}])
def test_invalid_drafts_fail_closed(bad):
    doc = block()
    with pytest.raises(IR4CADError):
        validate_draft(bad, build_steps(doc), doc)


def test_finish_selector_plan_no_missing_attributes():
    doc = CADDocument.load(ROOT / "examples/fillet.ir.json")
    steps = build_steps(doc)
    draft = {"steps": [{"id": s.id} for s in steps]}
    draft["steps"][-1]["selection"] = dict(steps[-1].selection)
    assert _apply_plan(doc, steps, draft)[-1].selection == steps[-1].selection
    draft["steps"][-1]["selection"]["expected_count"] += 1
    with pytest.raises(IR4CADError, match="edge count"):
        _apply_plan(doc, steps, draft)


def test_unimplemented_industrial_backend_does_not_emit_fake_script():
    with pytest.raises(UnsupportedFeature):
        codegen_ir(block(), ["sw_api"])


def test_generation_failure_removes_stale_success_artifacts(tmp_path):
    for name in ("geometry.json", "model.step", "model.stl", "model.FCStd"):
        (tmp_path / name).write_text("stale")
    result = run_generated(block(), "unsupported", [], tmp_path)
    assert result["status"] == "failed"
    assert not (tmp_path / "model.step").exists()
    assert not (tmp_path / "geometry.json").exists()


class EchoClient:
    def __init__(self):
        self.calls = []
    def ask_json(self, role, system, payload, schema):
        self.calls.append({"role": role, "usage": {}})
        return {"steps": [{"id": s["id"]} for s in payload["deterministic_steps"]]}


@pytest.mark.parametrize("backend", ["cadquery", "freecad"])
def test_pipeline_uses_accepted_candidate_artifacts(tmp_path, monkeypatch, backend):
    if backend == "freecad" and not find_freecad():
        pytest.skip("FreeCAD unavailable")
    import ir4cad.agents.llm as llm
    from ir4cad.pipeline import pipeline
    monkeypatch.setattr(llm, "JSONModelClient", EchoClient)
    summary = pipeline(ROOT / "examples/block.ir.json", tmp_path, mode="multi-agent", backends=[backend])
    result = summary["backends"][backend]
    assert result["execution"] == "accepted_llm_plan"
    assert "candidate" in Path(result["step"]).parts
    assert Path(result["executed_steps"]).is_file()
    assert not (tmp_path / backend / "model.step").exists()
    assert summary["llm_sequence_plan"]["accepted"] == [backend]
    assert len(json.loads((tmp_path / "llm_calls.json").read_text())) == 2


def test_planner_failure_is_recorded_and_falls_back(tmp_path, monkeypatch):
    import ir4cad.agents.llm as llm
    from ir4cad.pipeline import pipeline
    class BrokenClient(EchoClient):
        def ask_json(self, *args):
            raise IR4CADError("mock API failure")
    monkeypatch.setattr(llm, "JSONModelClient", BrokenClient)
    summary = pipeline(ROOT / "examples/block.ir.json", tmp_path, mode="llm")
    assert summary["backends"]["cadquery"]["execution"] == "rule_fallback"
    assert summary["llm_sequence_plan"]["accepted"] == []
    assert "mock API failure" in summary["llm_sequence_plan"]["checks"][0]["error"]


def test_finish_plan_passes_strict_geometry_gate(tmp_path):
    doc = CADDocument.load(ROOT / "examples/fillet.ir.json")
    result = guarded_generation(EchoClient(), doc, output=tmp_path)
    assert result["accepted"] == ["cadquery"], result["checks"]
