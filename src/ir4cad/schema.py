"""Versioned portable feature history; all geometry in mm and angles in radians."""

from __future__ import annotations

import math
from typing import Annotated, Literal, Union
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .io import read_json, write_json

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Frame(StrictModel):
    origin: Vec3 = (0, 0, 0)
    x_axis: Vec3 = (1, 0, 0)
    normal: Vec3 = (0, 0, 1)

    @model_validator(mode="after")
    def orthonormal(self):
        x, n = np.asarray(self.x_axis), np.asarray(self.normal)
        if not np.isclose(np.linalg.norm(x), 1, atol=1e-6) or not np.isclose(np.linalg.norm(n), 1, atol=1e-6):
            raise ValueError("frame axes must have unit length")
        if abs(float(np.dot(x, n))) > 1e-6:
            raise ValueError("frame x_axis must be perpendicular to normal")
        return self


class Line(StrictModel):
    kind: Literal["line"] = "line"
    start: Vec2
    end: Vec2

    @model_validator(mode="after")
    def nonzero(self):
        if np.linalg.norm(np.subtract(self.end, self.start)) < 1e-10:
            raise ValueError("zero length line")
        return self


class Arc(StrictModel):
    kind: Literal["arc"] = "arc"
    start: Vec2
    mid: Vec2
    end: Vec2

    @model_validator(mode="after")
    def noncollinear(self):
        a, b = np.subtract(self.mid, self.start), np.subtract(self.end, self.start)
        if abs(float(a[0] * b[1] - a[1] * b[0])) < 1e-12:
            raise ValueError("arc points are collinear")
        return self


class Circle(StrictModel):
    kind: Literal["circle"] = "circle"
    center: Vec2
    radius: float = Field(gt=0)


Curve = Annotated[Union[Line, Arc, Circle], Field(discriminator="kind")]


class Loop(StrictModel):
    curves: list[Curve] = Field(min_length=1)
    role: Literal["outer", "hole"] = "outer"

    @model_validator(mode="after")
    def closed(self):
        if any(c.kind == "circle" for c in self.curves):
            if len(self.curves) != 1:
                raise ValueError("a full circle must be a separate loop")
        else:
            for a, b in zip(self.curves, self.curves[1:] + self.curves[:1]):
                if not np.allclose(a.end, b.start, atol=1e-6, rtol=0):
                    raise ValueError("profile loop must be connected and closed")
        return self


class Sketch(StrictModel):
    id: str
    kind: Literal["sketch"] = "sketch"
    frame: Frame = Field(default_factory=Frame)
    loops: list[Loop] = Field(min_length=1)


class Extrude(StrictModel):
    id: str
    kind: Literal["extrude"] = "extrude"
    profile: str
    target: str | None = None
    forward: float = Field(ge=0)
    backward: float = Field(default=0, ge=0)
    boolean: Literal["new", "union", "cut", "intersect"] = "new"

    @model_validator(mode="after")
    def distance_and_target(self):
        if self.forward + self.backward <= 1e-10:
            raise ValueError("extrusion must have nonzero total length")
        if self.boolean != "new" and self.target is None:
            raise ValueError("boolean extrusion needs a target")
        if self.boolean == "new" and self.target is not None:
            raise ValueError("new extrusion must not have a target")
        return self


class Revolve(StrictModel):
    id: str
    kind: Literal["revolve"] = "revolve"
    profile: str
    target: str | None = None
    axis_origin: Vec3 = (0, 0, 0)
    axis_direction: Vec3 = (0, 1, 0)
    angle: float = Field(gt=0, le=2 * math.pi + 1e-8)
    boolean: Literal["new", "union", "cut", "intersect"] = "new"

    @model_validator(mode="after")
    def axis_and_target(self):
        if not np.isclose(np.linalg.norm(self.axis_direction), 1, atol=1e-6):
            raise ValueError("revolve axis must have unit length")
        if (self.boolean == "new") != (self.target is None):
            raise ValueError("boolean/target inconsistent")
        return self


class EdgeSelector(StrictModel):
    """Geometric edge selection, never backend topology indices."""

    axis: Literal["x", "y", "z"] | None = None
    position: float | None = None
    geometry: Literal["any", "line", "circle"] = "any"
    tolerance: float = Field(default=1e-5, gt=0)
    expected_count: int = Field(ge=1)

    @model_validator(mode="after")
    def axis_position(self):
        if (self.axis is None) != (self.position is None):
            raise ValueError("selector axis and position must be specified together")
        return self


class Finish(StrictModel):
    id: str
    kind: Literal["fillet", "chamfer"]
    target: str
    size: float = Field(gt=0)
    selector: EdgeSelector


class Unresolved(StrictModel):
    id: str
    kind: Literal["unresolved"] = "unresolved"
    source_command: str
    reason: str
    source_rows: list[list[float]]


Operation = Annotated[Union[Sketch, Extrude, Revolve, Finish, Unresolved], Field(discriminator="kind")]


class CADDocument(StrictModel):
    schema_version: Literal["0.1"] = "0.1"
    model_id: str = Field(min_length=1)
    units: Literal["mm"] = "mm"
    source: dict = Field(default_factory=dict)
    operations: list[Operation] = Field(min_length=1)
    outputs: list[str] = Field(min_length=1)
    partial: bool = False
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def dependencies(self):
        seen = {}
        for op in self.operations:
            if not op.id or op.id in seen:
                raise ValueError("operation IDs must be nonempty and unique")
            if isinstance(op, (Extrude, Revolve)):
                if not isinstance(seen.get(op.profile), Sketch):
                    raise ValueError(f"{op.id}: profile must reference an earlier sketch")
            target = getattr(op, "target", None)
            if target and (target not in seen or isinstance(seen[target], (Sketch, Unresolved))):
                raise ValueError(f"{op.id}: target must reference an earlier solid feature")
            seen[op.id] = op
        for out in self.outputs:
            if out not in seen or isinstance(seen[out], Sketch):
                raise ValueError(f"invalid solid output {out}")
        return self

    def save(self, path):
        return write_json(path, self.model_dump(mode="json"))

    @classmethod
    def load(cls, path):
        return cls.model_validate(read_json(path))
