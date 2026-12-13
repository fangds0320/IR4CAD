from pathlib import Path
import numpy as np
import h5py
import pytest
from ir4cad.importers.whucad import import_whucad, load_vector, audit, arc_points
from ir4cad.errors import IR4CADError

ROOT = Path(__file__).resolve().parents[1]


def sample(name):
    p = ROOT / "data" / "whucad_samples" / name
    return p if p.exists() else None


@pytest.mark.skipif(sample("100000000.h5") is None, reason="fetch upstream sample first")
def test_real_whucad_circle():
    doc = import_whucad(sample("100000000.h5"))
    assert doc.source["dataset"] == "WHUCAD"
    assert not doc.partial
    assert [op.kind for op in doc.operations] == ["sketch", "extrude"]
    assert doc.operations[0].loops[0].curves[0].kind == "circle"
    assert audit(sample("100000000.h5"))["shape"][1] == 33


@pytest.mark.skipif(sample("00000000.h5") is None, reason="fetch upstream sample first")
def test_advanced_feature_never_silently_dropped():
    doc = import_whucad(sample("00000000.h5"))
    assert any(op.kind == "unresolved" for op in doc.operations)
    partial = import_whucad(sample("00000000.h5"), prefix=True)
    assert partial.partial
    assert len(partial.operations) < len(doc.operations)


def test_invalid_shape_and_arcs(tmp_path):
    p = tmp_path / "bad.h5"
    with h5py.File(p, "w") as h:
        h.create_dataset("vec", data=np.zeros((2, 17)))
    with pytest.raises(IR4CADError, match="33"):
        load_vector(p)
    with pytest.raises(IR4CADError, match="degenerate"):
        arc_points(np.array([1.0, 1.0]), np.array([1.0, 1.0, 1.0, 64.0, 1.0]))


def test_signed_limits_are_geometrically_preserved(tmp_path):
    from ir4cad.backends.runner import run_backend

    rows = np.full((4, 33), -1.0, dtype=float)
    rows[:, 0] = [6, 2, 7, 5]
    rows[1, 1:3] = [128, 128]
    rows[1, 5] = 48
    rows[2, 6:13] = [128, 128, 128, 128, 128, 128, 128]
    rows[2, 13:17] = [96, 128, 0, 0]
    rows[2, 19] = 0
    p = tmp_path / "signed.npy"
    np.save(p, rows)
    doc = import_whucad(p)
    assert doc.operations[0].frame.origin[2] == pytest.approx(-0.25)
    result = run_backend(doc, "cadquery", tmp_path / "model")
    assert result["status"] == "ok"
    assert result["geometry"]["volume"] == pytest.approx(np.pi * (48 / 95) ** 2 * 0.25)
    assert result["geometry"]["bbox_min"][2] == pytest.approx(-0.25)
    assert result["geometry"]["bbox_max"][2] == pytest.approx(0)


def test_arc_direction_has_known_midpoint():
    row = np.array([1, 1, 1, 64, 1], dtype=float)
    mid, end = arc_points(np.array([0.0, 0.0]), row)
    assert mid == pytest.approx([2**-0.5, 1 - 2**-0.5])
    assert end == pytest.approx([1, 1])
