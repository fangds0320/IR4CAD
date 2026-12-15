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
            selection = op.selector.model_dump(mode="json")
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
    from .freecad import compile_freecad

    return {
        "cadquery": compile_cadquery,
        "freecad": compile_freecad,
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
}


def step_from_plan(step, proposal, topology, steps=None):
    """Only geometric selectors may change; all other semantics are locked."""
    from ..errors import IR4CADError
    from ..schema import EdgeSelector

    locked = step.to_dict()
    locked["profile"] = locked.get("sketch")
    locked["angle"] = locked.get("angle_rad")
    for key, value in proposal.items():
        if key in ("selection",):
            continue
        if key not in locked or value != locked[key]:
            raise IR4CADError(f"LLM changed locked parameter {key!r} on step {step.id}")
    nodes = [n for n in topology if n.get("step_id") == step.id]
    selection = proposal.get("selection")
    if nodes:
        if len(nodes) != 1 or selection is not None:
            raise IR4CADError(f"ambiguous selection proposals for {step.id}")
        selection = dict(nodes[0]["geometry"])
        selection.pop("kind", None)
    if selection is None:
        return ModelingStep(**step.to_dict())
    if step.kind not in ("fillet", "chamfer"):
        raise IR4CADError("only finish operations have an edge selector")
    try:
        selector = EdgeSelector.model_validate(selection)
    except ValueError as exc:
        raise IR4CADError(f"invalid geometric selector: {exc}") from exc
    if selector.expected_count != step.selection["expected_count"]:
        raise IR4CADError("LLM changed the required edge count")
    if selector.tolerance != step.selection["tolerance"]:
        raise IR4CADError("LLM changed the edge matching tolerance")
    rebuilt = ModelingStep(**step.to_dict())
    rebuilt.selection = selector.model_dump(mode="json")
    return rebuilt


def write_codegen(result, output, base="model"):
    if Path(base).name != base or any(c in base for c in "/\\:"):
        raise UnsupportedFeature("codegen base must be a filename, not a path")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for platform, block in result["platforms"].items():
        path = output / FILE_NAMES[platform].format(base=base)
        path.write_text(block["code"], encoding="utf-8")
        written.append(str(path))
    return written