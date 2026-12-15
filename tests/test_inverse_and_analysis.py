import pytest
import cadquery as cq
from ir4cad.importers.step_inverse import import_step_reverse
from ir4cad.backends.cadquery_backend import reconstruct
from ir4cad.metrics import compare_shapes, compare_step_files, geometry_passes
from ir4cad.errors import UnsupportedFeature
from ir4cad.experiment_analysis import analyze


@pytest.mark.parametrize("transformed", [False, True])
def test_inverse_prism_preserves_source_coordinates(tmp_path, transformed):
    shape = cq.Workplane("XY").box(80, 50, 20).val()
    if transformed:
        shape = shape.rotate((0, 0, 0), (1, 2, 3), 37).translate((10, -6, 8))
    source = tmp_path / "source.step"
    cq.exporters.export(shape, str(source))
    doc = import_step_reverse(source)
    result = reconstruct(doc, tmp_path / "rebuilt")
    assert geometry_passes(compare_step_files(result["step"], source))
    assert doc.source["geometry_verification"]["valid"]


@pytest.mark.parametrize("shape", [
    cq.Workplane("XY").rect(10, 10).rect(4, 4).extrude(30).val(),
    cq.Workplane("XY").circle(10).extrude(20).val(),
    cq.Compound.makeCompound([cq.Workplane("XY").box(1, 1, 1).val(),
                              cq.Workplane("XY").box(1, 1, 1).translate((4, 0, 0)).val()]),
])
def test_inverse_rejects_holes_curves_and_multiple_solids(tmp_path, shape):
    source = tmp_path / "source.step"
    cq.exporters.export(shape, str(source))
    with pytest.raises(UnsupportedFeature):
        import_step_reverse(source)


def test_equal_properties_do_not_prove_shape_equivalence():
    # Equal hole dimensions at different interior locations: same volume, area, bbox.
    stock = cq.Workplane("XY").box(20, 20, 10).val()
    tool = cq.Workplane("XY").center(3, 0).circle(1).extrude(20, both=True).val()
    a = stock.cut(tool)
    b = stock.cut(tool.translate((-6, 0, 0)))
    comparison = compare_shapes(a, b)
    assert comparison["volume_relative_error"] < 1e-10
    assert comparison["bbox_relative_error"] < 1e-10
    assert comparison["symmetric_difference_relative_volume"] > 0
    assert not geometry_passes(comparison)


def row(**updates):
    r = dict(suite="test_rule", stratum="manual", backend="freecad", worker_status="completed",
             decode_status="decoded", decode_failed=False, full_execution=True, valid_full=True,
             step_evaluated=True, step_brep_pass=False, failure_category="", backend_status="ok")
    r.update(updates)
    return r


def test_reference_failure_not_counted_as_accuracy_success():
    result = analyze([row()], [])
    f = result["funnel"][0]
    assert f["geometrically_valid"] == 1 and f["reference_passed"] == 0
    assert f["end_to_end_rate"] == 0 and f["reference_failed"] == 1
    assert result["layer_breakdown"][0]["reference_mismatch"] == 1


def test_unknown_missing_and_different_suites_not_pooled():
    result = analyze([row(suite="validation_rule", step_brep_pass=True),
                      row(step_evaluated=False), row(decode_status="unknown", full_execution=False, valid_full=False)], [])
    assert len(result["funnel"]) == 2
    test = next(f for f in result["funnel"] if f["suite"] == "test_rule")
    assert test["decode_unknown"] == 1 and test["valid_reference_not_evaluated"] == 1
    assert test["reference_failed"] == 0


def test_all_zero_tail_is_empty_and_small_positive_tail_safe():
    comp = dict(backend="freecad", suite="test_rule", stratum="manual", id="x", full_execution=True,
                type="official_step_reference", symmetric_difference_relative_volume=0., volume_relative_error=0.)
    assert analyze([], [comp])["high_tail"]["count"] == 0
    comp["symmetric_difference_relative_volume"] = 0.01
    assert analyze([], [comp])["high_tail"]["count"] == 1


def test_bad_input_cannot_leave_stale_success_summary(tmp_path):
    import json
    from ir4cad.pipeline import pipeline
    (tmp_path / "summary.json").write_text('{"status":"ok"}')
    source = tmp_path / "invalid.json"
    source.write_text('{"broken":true}')
    with pytest.raises(Exception):
        pipeline(source, tmp_path)
    assert not (tmp_path / "summary.json").exists()
    assert json.loads((tmp_path / "input_status.json").read_text())["status"] == "failed"
