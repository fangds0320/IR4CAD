"""Backend-neutral modeling-step list: the IR -> platform-program boundary.

The step list is the "generic CAD construction sequence" that every platform
compiler consumes. Sketch geometry stays symbolic (line/arc/circle) so that a
compiler can emit native sketch entities instead of polyline approximations.
"""

from __future__ import annotations

import math
from pathlib import Path

from ..errors import UnsupportedFeature
from ..schema import CADDocument, Extrude, Finish, Revolve

STRAIGHT = "line"
CURVED = "circle"


class ModelingStep:
    def __init__(self, **fields):
        self.__dict__.update(fields)

    def to_dict(self):
        return dict(self.__dict__)

    def __repr__(self):
        return f"ModelingStep({self.__dict__})"


def _curve_entry(shape_id, curve, loop_index):
    entry = {
        "shape_id": shape_id,
        "kind": curve.kind,
        "loop_index": loop_index,
        "start": list(curve.start) if curve.kind != "circle" else None,
        "end": list(curve.end) if curve.kind != "circle" else None,
        "mid": list(curve.mid) if curve.kind == "arc" else None,
        "center": list(curve.center) if curve.kind == "circle" else None,
        "radius": curve.radius if curve.kind == "circle" else None,
    }
    return entry


def _is_straight(curve, tolerance):
    if curve["kind"] == "line":
        return True
    if curve["kind"] == "circle":
        return False
    cross = (curve["end"][0] - curve["start"][0]) * (curve["mid"][1] - curve["start"][1]) - (
        curve["end"][1] - curve["start"][1]
    ) * (curve["mid"][0] - curve["start"][0])
    return abs(cross) <= tolerance


def _neutral_selection(target_step, selector, note):
    if selector.axis is not None or selector.position is not None:
        raise UnsupportedFeature(
            f"{note}: positional edge selection needs a real topology matcher; refusing to guess indices"
        )
    if selector.geometry == "any":
        return {
            "kind": "sketch_edges",
            "geometry": "any",
            "tolerance": selector.tolerance,
            "expected_count": selector.expected_count,
            "matches": "all",
        }
    matches = []
    for loop in target_step.edges:
        for curve in loop["curves"]:
            polarity = STRAIGHT if _is_straight(curve, selector.tolerance) else CURVED
            if polarity == selector.geometry:
                matches.append({"loop": loop["index"], "shape_id": curve["shape_id"]})
    if len(matches) != selector.expected_count:
        raise UnsupportedFeature(
            f"{note}: selector {selector.geometry!r} matched {len(matches)} sketch edges but "
            f"expected {selector.expected_count}; refusing to guess"
        )
    return {
        "kind": "sketch_edges",
        "geometry": selector.geometry,
        "tolerance": selector.tolerance,
        "expected_count": selector.expected_count,
        "matches": matches,
    }


def build_steps(doc: CADDocument):
    sketches_by_id = {}
    steps = []
    solid_steps = {}
    for op in doc.operations:
        if op.kind == "unresolved":
            raise UnsupportedFeature(f"{op.source_command}: {op.reason}")
        if op.kind == "sketch":
            if sum(loop.role == "outer" for loop in op.loops) != 1 or op.loops[0].role != "outer":
                raise UnsupportedFeature("v0.1 profiles require one outer loop followed by zero or more holes")
            sketches_by_id[op.id] = op
            cursor = 0
            loops = []
            for index, loop in enumerate(op.loops):
                loop_curves = []
                for curve in loop.curves:
                    cursor += 1
                    loop_curves.append(_curve_entry(f"s{cursor}", curve, index))
                loops.append({"index": index, "role": loop.role, "curves": loop_curves})
            steps.append(
                ModelingStep(
                    id=op.id,
                    kind="sketch",
                    origin=list(op.frame.origin),
                    x_axis=list(op.frame.x_axis),
                    normal=list(op.frame.normal),
                    loops=loops,
                    note="frame origin/x_axis/normal define the sketch plane in mm",
                )
            )
        elif isinstance(op, (Extrude, Revolve)):
            sketch = sketches_by_id.get(op.profile)
            if sketch is None:
                raise UnsupportedFeature(f"{op.id}: profile sketch not defined earlier")
            sketch_step = next(s for s in steps if s.id == sketch.id)
            if op.kind == "extrude":
                steps.append(
                    ModelingStep(
                        id=op.id,
                        kind="extrude",
                        sketch=sketch.id,
                        normal=list(sketch.frame.normal),
                        forward=op.forward,
                        backward=op.backward,
                        boolean=op.boolean,
                        target=op.target,
                        edges=sketch_step.loops,
                        note="backward extent offsets the sketch along -normal before extruding "
                        "forward+backward",
                    )
                )
            else:
                steps.append(
                    ModelingStep(
                        id=op.id,
                        kind="revolve",
                        sketch=sketch.id,
                        axis_origin=list(op.axis_origin),
                        axis_direction=list(op.axis_direction),
                        angle_deg=math.degrees(op.angle),
                        angle_rad=op.angle,
                        boolean=op.boolean,
                        target=op.target,
                        edges=sketch_step.loops,
                        note="revolution about a world-space axis",
                    )
                )
            solid_steps[op.id] = "solid"
        elif isinstance(op, Finish):
            if op.target not in solid_steps:
                raise UnsupportedFeature(f"{op.id}: finish on a non-solid or finish feature is not implemented")
            target_step = next(s for s in steps if s.id == op.target)
            selection = _neutral_selection(target_step, op.selector, op.id)
            steps.append(
                ModelingStep(
                    id=op.id,
                    kind=op.kind,
                    target=op.target,
                    size=op.size,
                    selection=selection,
                    source_step=target_step.id,
                )
            )
            solid_steps[op.id] = "finish"
        else:
            raise UnsupportedFeature(f"unsupported operation {op.kind}")
    return steps


def compiler_registry():
    from .cadquery import compile_cadquery
    from .com import compile_com
    from .freecad import compile_freecad

    return {
        "cadquery": compile_cadquery,
        "freecad": compile_freecad,
        "sw_api": lambda doc, steps: compile_com(doc, steps, platform="sw_api"),
        "inventor_api": lambda doc, steps: compile_com(doc, steps, platform="inventor_api"),
    }


def codegen_ir(doc: CADDocument, platforms, steps=None):
    if isinstance(platforms, str):
        platforms = [platforms]
    steps = list(steps) if steps is not None else build_steps(doc)
    registry = compiler_registry()
    outputs = {}
    for platform in platforms:
        if platform not in registry:
            raise UnsupportedFeature(f"no compiler for {platform!r}; choose from {sorted(registry)}")
        outputs[platform] = registry[platform](doc, steps)
    return {
        "model_id": doc.model_id,
        "schema_version": doc.schema_version,
        "step_count": len(steps),
        "steps": [s.to_dict() for s in steps],
        "platforms": outputs,
    }


FILE_NAMES = {
    "cadquery": "{base}.cq.py",
    "freecad": "{base}.FCMacro",
    "sw_api": "{base}.sw.py",
    "inventor_api": "{base}.inventor.py",
}


def step_from_plan(step, proposal, topology, steps=None):
    """Rebuild a neutral step from an LLM proposal, keeping geometry authoritative.

    Only selection-bearing steps (fillet/chamfer) can change; their plan entry
    must resolve every topology node to a sketch edge that already exists. Numeric
    parameters are taken from the deterministic step, never from the proposal.
    """
    from ..errors import IR4CADError

    if step.kind not in ("fillet", "chamfer"):
        for key in ("forward", "backward", "angle", "boolean", "target", "profile"):
            if key in proposal and proposal[key] is not step.__dict__.get(key):
                raise IR4CADError(f"LLM changed locked parameter {key!r} on step {step.id}")
        return step
    nodes = [n for n in topology if n.get("step_id") == step.id]
    if not nodes:
        raise IR4CADError(f"LLM offered no topology for {step.id}; cannot select an edge")
    edges_by_shape = {
        curve["shape_id"]: (loop, curve)
        for loop in step.edges
        for curve in loop["curves"]
    }
    steps = steps or []
    sketch_id = _sketch_of(step, steps) if steps else None
    sketch_step = next((s for s in steps if s.id == sketch_id), None)
    if sketch_step is None:
        raise UnsupportedFeature(f"{step.id}: needs the sketch that owns the selected edge, but it was not provided")
    matches = []
    for node in nodes:
        geometry = node.get("geometry") or {}
        if geometry.get("kind") not in ("line", "arc"):
            raise UnsupportedFeature(f"{step.id}: LLM topology kind {geometry.get('kind')!r} is not a sketch edge")
        chosen = node.get("shape_id")
        if chosen is None:
            raise IR4CADError(
                f"{step.id}: LLM named a geometric edge type but not which edge; "
                "an anchored edge selection is required and none was given"
            )
        if chosen not in edges_by_shape:
            raise IR4CADError(f"{step.id}: LLM selected unknown sketch edge {chosen!r}")
        _loop, curve = edges_by_shape[chosen]
        if geometry["kind"] == "line" and curve["kind"] != "line":
            raise IR4CADError(f"{step.id}: LLM called {chosen} a line but it is a {curve['kind']}")
        anchor = _world_anchor(sketch_step, curve, tolerance=node.get("tolerance", 1e-4))
        matches.append({"shape_id": chosen, "kind": geometry["kind"], "anchor": anchor,
                        "tolerance": node.get("tolerance", 1e-4)})
    rebuilt = ModelingStep(**step.to_dict())
    rebuilt.selection = {"kind": "plan_edges", "matches": matches, "source": "llm_plan"}
    return rebuilt


def _sketch_of(step, steps):
    for candidate in steps:
        if candidate.kind == "extrude" and step.source_step == candidate.id:
            return candidate.sketch
        if candidate.kind == "revolve" and step.source_step == candidate.id:
            return candidate.sketch
        if candidate.id == step.source_step and candidate.kind in ("fillet", "chamfer"):
            return _sketch_of(candidate, steps)
    raise UnsupportedFeature(f"{step.id}: cannot locate the sketch that owns the selected edge")


def _world_anchor(sketch_step, curve, tolerance):
    import numpy as np

    origin = np.asarray(sketch_step.origin, dtype=float)
    x_axis = np.asarray(sketch_step.x_axis, dtype=float)
    x_axis = x_axis / np.linalg.norm(x_axis)
    normal = np.asarray(sketch_step.normal, dtype=float)
    normal = normal / np.linalg.norm(normal)
    y_axis = np.cross(normal, x_axis)
    if curve["kind"] == "circle":
        center = origin + x_axis * curve["center"][0] + y_axis * curve["center"][1]
        return [center.tolist(), (center + normal * curve["radius"]).tolist()]
    start = origin + x_axis * curve["start"][0] + y_axis * curve["start"][1]
    end = origin + x_axis * curve["end"][0] + y_axis * curve["end"][1]
    return [start.tolist(), end.tolist()]


def write_codegen(result, output, base="model"):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for platform, block in result["platforms"].items():
        path = output / FILE_NAMES[platform].format(base=base)
        path.write_text(block["code"], encoding="utf-8")
        written.append(str(path))
    return written