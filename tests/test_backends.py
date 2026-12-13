import json
from pathlib import Path
import pytest
from ir4cad.schema import CADDocument
from ir4cad.backends.runner import find_freecad, run_backend
from ir4cad.metrics import compare_properties

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["block", "plate_hole", "ring", "tilted", "revolved_ring", "semicircle"])
def test_analytic_cadquery(name, tmp_path):
    path = ROOT / "examples" / f"{name}.ir.json"
    doc = CADDocument.load(path)
    expected = json.loads(path.read_text())["source"]["expected"]
    result = run_backend(doc, "cadquery", tmp_path / name)
    assert result["status"] == "ok", result.get("error")
    assert result["geometry"]["valid"]
    assert result["geometry"]["solid_count"] == 1
    assert result["geometry"]["volume"] == pytest.approx(expected["volume"], rel=1e-7)
    if "bbox_min" in expected:
        assert result["geometry"]["bbox_min"] == pytest.approx(expected["bbox_min"], abs=1e-6)
        assert result["geometry"]["bbox_max"] == pytest.approx(expected["bbox_max"], abs=1e-6)
    assert Path(result["step"]).is_file()
    assert Path(result["stl"]).is_file()


@pytest.mark.skipif(not find_freecad(), reason="FreeCAD runtime not available")
def test_independent_freecad_agreement(tmp_path):
    doc = CADDocument.load(ROOT / "examples" / "plate_hole.ir.json")
    cadquery = run_backend(doc, "cadquery", tmp_path / "cq")
    freecad = run_backend(doc, "freecad", tmp_path / "fc", timeout=60)
    assert freecad["status"] == cadquery["status"] == "ok", freecad.get("error")
    assert Path(freecad["native"]).is_file()
    comparison = compare_properties(cadquery["geometry"], freecad["geometry"])
    assert comparison["volume_relative_error"] < 1e-8
    assert comparison["bbox_relative_error"] < 1e-8


@pytest.mark.skipif(not (ROOT / "data/whucad_samples/100000020.h5").is_file(), reason="fetch real samples")
def test_real_whucad_two_feature_cross_backend(tmp_path):
    from ir4cad.importers.whucad import import_whucad

    doc = import_whucad(ROOT / "data/whucad_samples/100000020.h5")
    assert len([x for x in doc.operations if x.kind == "extrude"]) == 2
    cq = run_backend(doc, "cadquery", tmp_path / "cq")
    assert cq["status"] == "ok", cq.get("error")
    if find_freecad():
        fc = run_backend(doc, "freecad", tmp_path / "fc")
        assert fc["status"] == "ok", fc.get("error")
        assert fc["geometry"]["volume"] == pytest.approx(cq["geometry"]["volume"], rel=1e-8)


@pytest.mark.skipif(not find_freecad(), reason="FreeCAD runtime not available")
def test_freecad_saved_native_document_recomputes(tmp_path):
    import os
    import subprocess

    doc = CADDocument.load(ROOT / "examples/block.ir.json")
    result = run_backend(doc, "freecad", tmp_path / "fc")
    assert result["status"] == "ok", result.get("error")
    exe = Path(find_freecad())
    python = exe.with_name("python.exe")
    if not python.is_file():
        pytest.skip("portable FreeCAD Python needed for native editing test")
    output = tmp_path / "edited.json"
    script = tmp_path / "edit_native.py"
    script.write_text(
        "def main():\n"
        "    import FreeCAD as App\n    import json, os\n"
        "    d=App.openDocument(os.environ['TEST_NATIVE'])\n"
        "    d.getObject('base_tool').LengthFwd=30\n    d.recompute()\n"
        "    volume=d.getObject('base_tool').Shape.Volume\n"
        "    with open(os.environ['TEST_OUTPUT'],'w') as f: json.dump({'volume':volume},f)\n"
        "    App.closeDocument(d.Name)\nmain()\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update(
        TEST_NATIVE=result["native"], TEST_OUTPUT=str(output), PYTHONPATH=str(exe.parent.parent / "lib")
    )
    env.pop("PYTHONHOME", None)
    proc = subprocess.run([str(python), str(script)], env=env, capture_output=True, timeout=30)
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")
    assert json.loads(output.read_text())["volume"] == pytest.approx(80 * 50 * 30)


@pytest.mark.skipif(not (ROOT / "data/whucad_samples/100000001.h5").is_file(), reason="fetch real samples")
def test_real_whucad_origin_axis_revolve(tmp_path):
    from ir4cad.importers.whucad import import_whucad

    doc = import_whucad(ROOT / "data/whucad_samples/100000001.h5")
    assert any(x.kind == "revolve" for x in doc.operations)
    result = run_backend(doc, "cadquery", tmp_path / "cq")
    assert result["status"] == "ok", result.get("error")
    assert result["geometry"]["volume"] > 0
