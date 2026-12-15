"""Weak STEP/BREP -> IR reconstruction via analytic face recognition.

Scope is deliberately narrow: one solid built as a prismatic body (a planar
cross-section extruded along a straight normal). Edges of the section wire are
classified into lines and arcs from their underlying OCCT curve, for a polygonal
prismatic solid only. Cylindrical side faces, holes, splines and
anything else are *rejected* with an explicit reason; nothing is guessed.

Runs on CadQuery's OCCT importer, so no FreeCAD and no LLM are needed.
"""

import math
from pathlib import Path

import numpy as np

from ..errors import IR4CADError, UnsupportedFeature
from ..io import sha256
from ..schema import CADDocument

PLANE_TOL = 1e-6
PARALLEL_TOL = 1.0 - 1e-9


def _read_step(path):
    try:
        import cadquery as cq
    except ImportError as exc:  # pragma: no cover
        raise UnsupportedFeature("STEP import needs CadQuery: pip install -e .[cad]") from exc
    if Path(path).suffix.lower() not in (".step", ".stp"):
        raise UnsupportedFeature("inverse conversion accepts .step/.stp only")
    try:
        workplane = cq.importers.importStep(str(path))
    except Exception as exc:
        raise IR4CADError(f"STEP import failed: {exc}") from None
    return cq.Compound.makeCompound(workplane.vals())


def _point(value):
    if isinstance(value, np.ndarray):
        return value.astype(float)
    if hasattr(value, "x") and hasattr(value, "y") and hasattr(value, "z"):
        return np.asarray([value.x, value.y, value.z], dtype=float)
    if hasattr(value, "toTuple"):
        return np.asarray(value.toTuple(), dtype=float)
    if isinstance(value, (tuple, list)):
        return np.asarray(value, dtype=float)
    raise TypeError(f"cannot interpret {type(value).__name__} as a 3D point")


def _planar_faces(shape):
    return [f for f in shape.Faces() if f.geomType() == "PLANE"]


def _face_frame(face):
    normal = _point(face.normalAt(0.5, 0.5)[0])
    point = _point(face.Center())
    return point, normal / np.linalg.norm(normal)


def _coplanar_pair(shape):
    """Find two anti-parallel planar caps with equal area; front points away from back."""
    faces = _planar_faces(shape)
    best = None
    for i, a in enumerate(faces):
        for j in range(i + 1, len(faces)):
            b = faces[j]
            pa, na = _face_frame(a)
            pb, nb = _face_frame(b)
            if float(np.dot(na, nb)) > -PARALLEL_TOL:
                continue
            distance = abs(float(np.dot(pb - pa, na)))
            if distance <= PLANE_TOL:
                continue
            area_a, area_b = float(a.Area()), float(b.Area())
            if abs(area_a - area_b) > 1e-6 * max(area_a, 1.0):
                continue
            if best is None or distance > best["thickness"]:
                inward = na if float(np.dot(pb - pa, na)) > 0 else -na
                best = {
                    "front_index": i,
                    "back_index": j,
                    "front": a,
                    "back": b,
                    "front_point": pa,
                    "back_point": pb,
                    "normal": inward,
                    "thickness": distance,
                }
    return best


def _outline(face, origin, x_axis, y_axis, tol=1e-5):
    """Project the outer wire of a planar face into a closed 2D sketch loop."""
    try:
        wires = face.outerWire()
    except Exception as exc:  # pragma: no cover
        raise UnsupportedFeature(f"cannot read section outline: {exc}") from None
    edges = list(wires.Edges())
    if not edges:
        raise UnsupportedFeature("section wire has no edges")
    segments = []
    for edge in edges:
        kind = edge.geomType()
        if kind not in ("LINE", "CIRCLE"):
            raise UnsupportedFeature(f"section edge type {kind!r} is not supported in the inverse path")
        start = _to2d(_point(edge.startPoint()), origin, x_axis, y_axis)
        end = _to2d(_point(edge.endPoint()), origin, x_axis, y_axis)
        mid = _to2d(_point(edge.positionAt(0.5)), origin, x_axis, y_axis)
        segments.append({"kind": "line" if kind == "LINE" else "arc", "start": start, "end": end, "mid": mid})
    return _chain(segments, tol)


def _chain(segments, tol):
    if not segments:
        raise UnsupportedFeature("section wire has no edges")
    ordered = [segments.pop(0)]
    while segments:
        current = ordered[-1]["end"]
        found = None
        for index, segment in enumerate(segments):
            if _dist(segment["start"], current) <= tol:
                found = (index, segment)
                break
            if _dist(segment["end"], current) <= tol:
                found = (index, {"kind": segment["kind"], "start": segment["end"],
                                 "end": segment["start"], "mid": segment["mid"]})
                break
        if found is None:
            raise UnsupportedFeature("recovered outline is not a closed loop")
        index, segment = found
        segments.pop(index)
        ordered.append(segment)
    if _dist(ordered[-1]["end"], ordered[0]["start"]) > tol:
        raise UnsupportedFeature("recovered outline is not a closed loop")
    for segment in ordered:
        if segment["kind"] == "line":
            segment.pop("mid", None)
    return ordered


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _to2d(point3, origin, x_axis, y_axis):
    p = np.asarray(point3, dtype=float) - origin
    return [float(np.dot(p, x_axis)), float(np.dot(p, y_axis))]
def import_step_reverse(path, *, model_id=None):
    shape = _read_step(path)
    solids = shape.Solids()
    if len(solids) != 1:
        raise UnsupportedFeature(f"inverse path supports exactly one solid, got {len(solids)}")
    solid = solids[0]
    if not solid.isValid():
        raise UnsupportedFeature("invalid input solid")
    if any(face.innerWires() for face in solid.Faces()):
        raise UnsupportedFeature("holes/inner wires are not supported by this experimental inverse path")
    cap = _coplanar_pair(solid)
    if cap is None:
        raise UnsupportedFeature("no anti-parallel equal-area cap pair (not a prismatic extrusion)")
    all_faces = _planar_faces(solid)
    cap_indices = {cap["front_index"], cap["back_index"]}
    side_faces = [face for index, face in enumerate(all_faces) if index not in cap_indices]
    for face in solid.Faces():
        if face.geomType() not in ("PLANE",):
            raise UnsupportedFeature(f"non-planar side face {face.geomType()!r} is not handled")
    if side_faces and any(face.geomType() != "PLANE" for face in side_faces):
        raise UnsupportedFeature("side faces must be planar in this inverse path")
    for face in side_faces:
        _unused, normal = _face_frame(face)
        if abs(float(np.dot(normal, cap["normal"]))) > 1e-6:
            raise UnsupportedFeature("side face is not parallel to the extrusion direction")
    origin = cap["front_point"]
    normal = cap["normal"]
    # Choose the sketch x_axis directly from the first straight cap edge in 3D.
    first_line = None
    for edge in cap["front"].outerWire().Edges():
        if edge.geomType() == "LINE":
            d = _point(edge.endPoint()) - _point(edge.startPoint())
            d -= normal * float(np.dot(d, normal))
            if np.linalg.norm(d) > 1e-9:
                first_line = d / np.linalg.norm(d)
                break
    if first_line is None:
        raise UnsupportedFeature("section outline has no straight edge to anchor the sketch frame")
    x_axis = _world_from_2d(first_line, normal)
    y_axis = np.cross(normal, x_axis)
    y_axis = y_axis / np.linalg.norm(y_axis)
    curves = _outline(cap["front"], origin, x_axis, y_axis)
    sketch = {
        "id": "sketch_0001",
        "kind": "sketch",
        "frame": {"origin": origin.tolist(), "x_axis": x_axis.tolist(), "normal": normal.tolist()},
        "loops": [{"role": "outer", "curves": curves}],
    }
    extrude = {
        "id": "feature_0001",
        "kind": "extrude",
        "profile": "sketch_0001",
        "target": None,
        "forward": float(cap["thickness"]),
        "backward": 0.0,
        "boolean": "new",
    }
    from ..schema import Extrude, Sketch

    Sketch.model_validate(sketch)
    Extrude.model_validate(extrude)
    doc = CADDocument.model_validate(
        {
            "model_id": model_id or Path(path).stem,
            "source": {
                "dataset": "STEP",
                "encoding": "inverse_weak",
                "path": str(Path(path).resolve()),
                "sha256": sha256(path),
                "coordinate_scale_to_mm": 1.0,
                "inverse_note": "experimental polygonal prism recognition; original feature history is not recovered; "
                                "holes, curved faces and splines are rejected; geometry verified in source coordinates.",
            },
            "operations": [sketch, extrude],
            "outputs": ["feature_0001"],
            "partial": False,
            "warnings": [
                f"inverse_weak: recognised {len(curves)} outline edges and thickness "
                f"{cap['thickness']:.6f} mm",
            ],
        }
    )

    import cadquery as cq
    from ..backends.cadquery_backend import wires
    from ..metrics import compare_shapes, geometry_passes
    ws = wires(cq, doc.operations[0])
    rebuilt = cq.Solid.extrudeLinear(ws[0], ws[1:], cq.Vector(*normal).multiply(cap["thickness"]))
    comparison = compare_shapes(rebuilt, solid)
    if not geometry_passes(comparison):
        raise UnsupportedFeature(f"inverse geometry differs from source STEP: {comparison}")
    doc.source["geometry_verification"] = comparison
    return doc


def _world_from_2d(vec, normal):
    candidate = np.asarray(vec, dtype=float)
    candidate -= normal * float(np.dot(candidate, normal))
    norm = np.linalg.norm(candidate)
    if norm <= 1e-12:  # pragma: no cover
        raise UnsupportedFeature("sketch x_axis degenerates against the section normal")
    return candidate / norm