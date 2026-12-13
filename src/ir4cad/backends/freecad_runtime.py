"""Runs inside FreeCAD Python, deliberately standard-library-only."""


def main():
    import json
    import math
    import os
    from pathlib import Path
    import time
    import traceback
    import FreeCAD as App
    import Part
    import Sketcher  # noqa: F401

    print("IR4CAD runtime started", flush=True)
    input_path = Path(os.environ["IR4CAD_INPUT"])
    output = Path(os.environ["IR4CAD_OUTPUT"])
    output.mkdir(parents=True, exist_ok=True)
    print("IR4CAD paths", input_path, output, flush=True)
    data = json.loads(input_path.read_text(encoding="utf-8-sig"))
    doc = App.newDocument("IR4CAD")
    objects = {}
    trace = []
    start = time.perf_counter()
    try:
        for op in data["operations"]:
            kind, oid = op["kind"], op["id"]
            if kind == "unresolved":
                raise RuntimeError(op["reason"])
            if kind == "sketch":
                if sum(x["role"] == "outer" for x in op["loops"]) != 1:
                    raise RuntimeError("one outer loop required")
                obj = doc.addObject("Sketcher::SketchObject", oid)
                f = op["frame"]
                x, n = App.Vector(*f["x_axis"]), App.Vector(*f["normal"])
                obj.Placement = App.Placement(App.Vector(*f["origin"]), App.Rotation(x, n.cross(x), n, "ZXY"))
                for loop in op["loops"]:
                    for c in loop["curves"]:

                        def v(p):
                            return App.Vector(p[0], p[1], 0)

                        if c["kind"] == "line":
                            geo = Part.LineSegment(v(c["start"]), v(c["end"]))
                        elif c["kind"] == "arc":
                            geo = Part.Arc(v(c["start"]), v(c["mid"]), v(c["end"]))
                        else:
                            geo = Part.Circle(v(c["center"]), App.Vector(0, 0, 1), c["radius"])
                        obj.addGeometry(geo, False)
            elif kind in ("extrude", "revolve"):
                sketch = objects[op["profile"]]
                if kind == "extrude":
                    obj = doc.addObject("Part::Extrusion", oid + "_tool")
                    obj.Base = sketch
                    obj.DirMode = "Custom"
                    obj.Dir = sketch.Placement.Rotation.multVec(App.Vector(0, 0, 1))
                    obj.LengthFwd = op["forward"]
                    obj.LengthRev = op["backward"]
                    obj.Solid = True
                else:
                    obj = doc.addObject("Part::Revolution", oid + "_tool")
                    obj.Source = sketch
                    obj.Base = App.Vector(*op["axis_origin"])
                    obj.Axis = App.Vector(*op["axis_direction"])
                    obj.Angle = math.degrees(op["angle"])
                    obj.Solid = True
                doc.recompute()
                if op["boolean"] != "new":
                    tool = obj
                    cls = {"union": "Part::Fuse", "cut": "Part::Cut", "intersect": "Part::Common"}[
                        op["boolean"]
                    ]
                    obj = doc.addObject(cls, oid)
                    obj.Base = objects[op["target"]]
                    obj.Tool = tool
                    obj.Refine = True
            else:
                target = objects[op["target"]]
                selector = op["selector"]
                indices = []
                for i, edge in enumerate(target.Shape.Edges):
                    curve_type = type(edge.Curve).__name__.lower()
                    if selector["geometry"] != "any" and selector["geometry"] not in curve_type:
                        continue
                    axis = selector.get("axis")
                    if axis is not None:
                        bb = edge.BoundBox
                        lo, hi = getattr(bb, axis.upper() + "Min"), getattr(bb, axis.upper() + "Max")
                        if (
                            max(abs(lo - selector["position"]), abs(hi - selector["position"]))
                            > selector["tolerance"]
                        ):
                            continue
                    indices.append(i + 1)
                if len(indices) != selector["expected_count"]:
                    raise RuntimeError("ambiguous geometric selector")
                cls = "Part::Fillet" if kind == "fillet" else "Part::Chamfer"
                obj = doc.addObject(cls, oid)
                obj.Base = target
                obj.Edges = [(i, op["size"], op["size"]) for i in indices]
            objects[oid] = obj
            doc.recompute()
            if kind != "sketch":
                if obj.Shape.isNull() or not obj.Shape.isValid() or not obj.Shape.Solids:
                    raise RuntimeError(oid + " produced invalid/empty geometry: " + str(obj.State))
            trace.append({"operation": oid, "kind": kind, "status": "ok"})
        selected = [objects[o] for o in data["outputs"]]
        shape = selected[0].Shape if len(selected) == 1 else Part.makeCompound([o.Shape for o in selected])
        bb = shape.BoundBox
        stats = {
            "valid": shape.isValid(),
            "solid_count": len(shape.Solids),
            "volume": shape.Volume,
            "area": shape.Area,
            "bbox_min": [bb.XMin, bb.YMin, bb.ZMin],
            "bbox_max": [bb.XMax, bb.YMax, bb.ZMax],
            "center_of_mass": list(shape.CenterOfGravity),
            "face_count": len(shape.Faces),
            "edge_count": len(shape.Edges),
            "units": "mm",
        }
        Part.export(selected, str(output / "model.step"))
        import MeshPart

        mesh = MeshPart.meshFromShape(
            Shape=shape, LinearDeflection=0.001, AngularDeflection=0.05, Relative=False
        )
        mesh.write(str(output / "model.stl"))
        for obj in doc.Objects:
            if getattr(obj, "ViewObject", None) is not None:
                obj.ViewObject.Visibility = obj in selected
        doc.saveAs(str(output / "model.FCStd"))
        result = {
            "backend": "freecad",
            "backend_version": ".".join(App.Version()[:3]),
            "status": "partial" if data["partial"] else "ok",
            "geometry": stats,
            "seconds": time.perf_counter() - start,
            "partial": data["partial"],
            "step": str(output / "model.step"),
            "stl": str(output / "model.stl"),
            "native": str(output / "model.FCStd"),
            "editable_native_history": True,
        }
        (output / "geometry.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    except Exception as exc:
        trace.append({"status": "failed", "error": str(exc), "traceback": traceback.format_exc()})
        result = {"backend": "freecad", "status": "failed", "error": str(exc)}
    finally:
        (output / "trace.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")
        (output / "backend_result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        App.closeDocument(doc.Name)


if __name__ == "__main__":
    main()
