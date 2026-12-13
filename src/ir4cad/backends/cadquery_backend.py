"""A real headless CadQuery/OCCT backend, not a numeric mock."""

from pathlib import Path
import time
import numpy as np
from ..errors import BackendUnavailable, IR4CADError, UnsupportedFeature
from ..io import write_json


def _cq():
    try:
        import cadquery as cq

        return cq
    except ImportError as exc:
        raise BackendUnavailable("Install CAD support: pip install -e .[cad]") from exc


def vector(cq, frame, xy):
    x, n, o = map(np.array, [frame.x_axis, frame.normal, frame.origin])
    return cq.Vector(*(o + x * xy[0] + np.cross(n, x) * xy[1]))


def wires(cq, sketch):
    result = []
    if sum(loop.role == "outer" for loop in sketch.loops) != 1 or sketch.loops[0].role != "outer":
        raise UnsupportedFeature("v0.1 profiles require one outer loop followed by zero or more holes")
    for loop in sketch.loops:
        edges = []
        for curve in loop.curves:
            if curve.kind == "line":
                edges.append(
                    cq.Edge.makeLine(
                        vector(cq, sketch.frame, curve.start), vector(cq, sketch.frame, curve.end)
                    )
                )
            elif curve.kind == "arc":
                edges.append(
                    cq.Edge.makeThreePointArc(
                        vector(cq, sketch.frame, curve.start),
                        vector(cq, sketch.frame, curve.mid),
                        vector(cq, sketch.frame, curve.end),
                    )
                )
            else:
                edges.append(
                    cq.Edge.makeCircle(
                        curve.radius, vector(cq, sketch.frame, curve.center), cq.Vector(*sketch.frame.normal)
                    )
                )
        result.append(cq.Wire.assembleEdges(edges))
    return result


def select_edges(shape, selector):
    selected = []
    for edge in shape.Edges():
        if selector.geometry != "any" and edge.geomType().lower() != selector.geometry:
            continue
        if selector.axis is not None:
            bb = edge.BoundingBox()
            lo, hi = getattr(bb, selector.axis + "min"), getattr(bb, selector.axis + "max")
            if max(abs(lo - selector.position), abs(hi - selector.position)) > selector.tolerance:
                continue
        selected.append(edge)
    if len(selected) != selector.expected_count:
        raise IR4CADError(f"ambiguous edge selector: expected {selector.expected_count}, got {len(selected)}")
    return selected


def statistics(shape):
    bb = shape.BoundingBox()
    return {
        "valid": bool(shape.isValid()),
        "solid_count": len(shape.Solids()),
        "volume": float(shape.Volume()),
        "area": float(shape.Area()),
        "bbox_min": [bb.xmin, bb.ymin, bb.zmin],
        "bbox_max": [bb.xmax, bb.ymax, bb.zmax],
        "center_of_mass": list(shape.Center().toTuple()),
        "face_count": len(shape.Faces()),
        "edge_count": len(shape.Edges()),
        "units": "mm",
    }


def reconstruct(doc, output):
    cq = _cq()
    start = time.perf_counter()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    sketches, solids, trace = {}, {}, []
    for op in doc.operations:
        t = time.perf_counter()
        try:
            if op.kind == "unresolved":
                raise UnsupportedFeature(f"{op.source_command}: {op.reason}")
            if op.kind == "sketch":
                sketches[op.id] = op
            elif op.kind in ("extrude", "revolve"):
                sk = sketches[op.profile]
                ws = wires(cq, sk)
                if op.kind == "extrude":
                    n = cq.Vector(*sk.frame.normal)
                    shift = n.multiply(-op.backward)
                    ws = [w.translate(shift) for w in ws]
                    tool = cq.Solid.extrudeLinear(ws[0], ws[1:], n.multiply(op.forward + op.backward))
                else:
                    a = cq.Vector(*op.axis_origin)
                    b = a + cq.Vector(*op.axis_direction)
                    tool = cq.Solid.revolve(ws[0], ws[1:], op.angle * 180 / np.pi, a, b)
                if op.boolean == "new":
                    result = tool
                else:
                    target = solids[op.target]
                    result = {"union": target.fuse, "cut": target.cut, "intersect": target.intersect}[
                        op.boolean
                    ](tool)
                solids[op.id] = result.clean()
            else:
                shape = solids[op.target]
                selected = select_edges(shape, op.selector)
                solids[op.id] = (
                    shape.fillet(op.size, selected)
                    if op.kind == "fillet"
                    else shape.chamfer(op.size, None, selected)
                )
            if op.id in solids and (not solids[op.id].isValid() or not solids[op.id].Solids()):
                raise IR4CADError("operation produced an invalid or empty solid")
            trace.append(
                {"operation": op.id, "kind": op.kind, "status": "ok", "seconds": time.perf_counter() - t}
            )
        except Exception as exc:
            trace.append({"operation": op.id, "kind": op.kind, "status": "failed", "error": str(exc)})
            write_json(output / "trace.json", trace)
            raise IR4CADError(f"{op.id}: {exc}") from exc
    shapes = [solids[k] for k in doc.outputs]
    shape = shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)
    stats = statistics(shape)
    cq.exporters.export(shape, str(output / "model.step"))
    if not shape.exportStl(str(output / "model.stl"), tolerance=0.001, angularTolerance=0.05):
        raise IR4CADError("STL export failed")
    write_json(output / "geometry.json", stats)
    write_json(output / "trace.json", trace)
    return {
        "backend": "cadquery",
        "backend_version": cq.__version__,
        "status": "partial" if doc.partial else "ok",
        "seconds": time.perf_counter() - start,
        "geometry": stats,
        "step": str(output / "model.step"),
        "stl": str(output / "model.stl"),
        "partial": doc.partial,
        "editable_native_history": False,
    }
