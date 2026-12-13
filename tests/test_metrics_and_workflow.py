from pathlib import Path
import pytest
import numpy as np
from ir4cad.metrics import point_distances, compare_meshes
from ir4cad.schema import CADDocument
from ir4cad.backends.runner import run_backend
from ir4cad.pipeline import pipeline
from ir4cad.benchmark import benchmark
from ir4cad.agents.llm import guarded_generation, validate_draft
from ir4cad.codegen.neutral import build_steps
from ir4cad.errors import IR4CADError

ROOT = Path(__file__).resolve().parents[1]


def test_distances_and_no_implicit_alignment():
    p = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
    q = p + [1.0, 0.0, 0.0]
    result = point_distances(p, q)
    assert result["chamfer_squared"] > 0
    assert result["hausdorff_sampled"] == 1


def test_pipeline_and_benchmark_denominators(tmp_path):
    source = ROOT / "examples" / "plate_hole.ir.json"
    result = pipeline(source, tmp_path / "single", backends=["cadquery"], mesh_samples=200)
    assert result["status"] == "ok" and not result["ground_truth_evaluated"]
    assert (tmp_path / "single" / "summary.json").is_file()
    report = benchmark(
        ROOT / "examples", tmp_path / "batch", backends=["cadquery"], limit=2, mesh_samples=200
    )
    assert report["sample_count"] == 2
    assert report["statistics"]["cadquery"]["attempted"] == 2
    assert (tmp_path / "batch" / "results.csv").exists()


class FakeClient:
    def __init__(self, draft):
        self.draft = draft
        self.calls = []

    def ask_json(self, role, system, payload, schema):
        self.calls.append(role)
        return self.draft


def _baseline_draft(doc):
    return {
        "steps": [{"id": op.id} for op in doc.operations],
        "topology": [],
    }


def test_llm_draft_validation_and_guarded_generation():
    doc = CADDocument.load(ROOT / "examples" / "block.ir.json")
    steps = build_steps(doc)
    draft = _baseline_draft(doc)
    assert validate_draft(draft, steps, doc) is draft

    invented = {"steps": [{"id": "not_a_feature"}], "topology": []}
    with pytest.raises(IR4CADError):
        validate_draft(invented, steps, doc)

    indexed = {"steps": draft["steps"], "topology": [{"id": "e0", "geometry": {"kind": "line", "index0": 1}}]}
    with pytest.raises(IR4CADError):
        validate_draft(indexed, steps, doc)

    result = guarded_generation(FakeClient(draft), doc, platforms=("cadquery",), multi_agent=True)
    assert result["accepted"] == ["cadquery"]
    assert len(result["checks"][0]["comparison"]) > 0


def test_llm_draft_discarded_when_geometry_diverges():
    doc = CADDocument.load(ROOT / "examples" / "block.ir.json")
    bad = {"steps": [], "topology": []}
    for op in doc.operations:
        entry = {"id": op.id}
        if op.kind == "extrude":
            entry["backward"] = "tampered"
        bad["steps"].append(entry)
    result = guarded_generation(FakeClient(bad), doc, platforms=("cadquery",))
    assert result["accepted"] == []
    assert "cadquery" in result["rejected"]
    assert "locked parameter" in result["checks"][0]["error"]


def test_mesh_metric_is_sampled(tmp_path):
    doc = CADDocument.load(ROOT / "examples" / "block.ir.json")
    a = run_backend(doc, "cadquery", tmp_path / "a")
    result = compare_meshes(a["stl"], a["stl"], count=1000, seed=1)
    assert result["chamfer_squared"] > 0
    assert result["alignment"] == "none"