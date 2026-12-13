"""WHUCAD 33-column decoder, pinned against the upstream cadlib implementation.

Not DeepCAD's 17-column format. Advanced CATIA index-based selections remain
losslessly stored as unresolved nodes; they are never guessed across backends.
"""

import math
from pathlib import Path
import h5py
import numpy as np
from ..errors import IR4CADError
from ..io import sha256
from ..schema import CADDocument

COMMANDS = [
    "Line",
    "Arc",
    "Circle",
    "Spline",
    "SCP",
    "EOS",
    "SOL",
    "Ext",
    "Rev",
    "Pocket",
    "Groove",
    "Shell",
    "Chamfer",
    "Fillet",
    "Draft",
    "Mirror",
    "Hole",
    "Topo",
    "Select",
    "MirrorStart",
    "NoSharedIncluded",
    "NoSharedIncludedEnd",
    "AllOrientedIncluded1",
    "AllOrientedIncluded2",
    "AllOrientedIncludedEnd",
    "AllPartiallySharedIncluded",
    "AllPartiallySharedIncludedEnd",
]
FEATURES = set(range(7, 17))
SUPPORTED = {0, 1, 2, 5, 6, 7, 9}
UPSTREAM_REVISION = "87c85a74d233115b85a4aaef95b5b301038d6025"


def load_vector(path, key="vec"):
    path = Path(path)
    if path.suffix.lower() == ".npy":
        vec = np.load(path, allow_pickle=False)
    else:
        with h5py.File(path, "r") as h:
            if key not in h:
                raise IR4CADError(f"HDF5 key {key!r} missing; available: {list(h.keys())}")
            vec = h[key][:]
    vec = np.asarray(vec, dtype=float)
    if vec.ndim != 2 or vec.shape[1] != 33 or not len(vec):
        raise IR4CADError(f"WHUCAD requires nonempty N x 33, got {vec.shape}; DeepCAD is a different format")
    if not np.isfinite(vec).all():
        raise IR4CADError("sequence contains NaN or infinity")
    ids = vec[:, 0]
    if not np.equal(ids, np.floor(ids)).all() or ((ids < 0) | (ids >= len(COMMANDS))).any():
        raise IR4CADError("invalid WHUCAD command ID")
    return vec


def audit(path, key="vec"):
    vec = load_vector(path, key)
    ids, counts = np.unique(vec[:, 0].astype(int), return_counts=True)
    return {
        "path": str(path),
        "shape": list(vec.shape),
        "sha256": sha256(path),
        "commands": {COMMANDS[i]: int(n) for i, n in zip(ids, counts)},
        "requires_advanced_mapping": any(i not in SUPPORTED for i in ids),
    }


def plane_from_polar(theta, phi, gamma):
    n = np.array([math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi), math.cos(theta)])
    rx = np.array([math.cos(theta) * math.cos(phi), math.cos(theta) * math.sin(phi), -math.sin(theta)])
    x = rx * math.cos(gamma) + np.cross(n, rx) * math.sin(gamma)
    return x.tolist(), n.tolist()


def arc_points(start, row, quantized=True):
    end = np.asarray(row[1:3], dtype=float)
    sweep = row[3] / 256 * 2 * math.pi if quantized else row[3]
    sign = int(row[4])
    if sign not in (0, 1) or not 0 < sweep < 2 * math.pi:
        raise IR4CADError("invalid arc sweep or direction flag")
    delta = end - start
    length = float(np.linalg.norm(delta))
    if length < 1e-10:
        raise IR4CADError("degenerate arc (upstream visual fallback is intentionally not used)")
    radius = length / (2 * math.sin(sweep / 2))
    vertical = np.array([delta[1], -delta[0]]) / length
    if sign == 0:
        vertical = -vertical
    center = (start + end) / 2 - vertical * radius * math.cos(sweep / 2)
    angle = math.atan2(start[1] - center[1], start[0] - center[0])
    mid_angle = angle + (sweep / 2 if sign == 1 else -sweep / 2)
    mid = center + radius * np.array([math.cos(mid_angle), math.sin(mid_angle)])
    return mid, end


def decode_profile(rows, size, scale, quantized):
    groups = []
    current = []
    for row in rows:
        cmd = int(row[0])
        if cmd == 6:
            if current:
                groups.append(current)
            current = []
        elif cmd in (0, 1, 2):
            current.append(row)
        else:
            raise IR4CADError(f"unsupported profile command {COMMANDS[cmd]}")
    if current:
        groups.append(current)
    if not groups:
        raise IR4CADError("feature has no sketch loops")
    factor = size / (256 / 2 * 0.75 - 1) * scale

    def point(p):
        return ((np.asarray(p) - 128) * factor).tolist()

    loops = []
    for idx, group in enumerate(groups):
        curves = []
        start = np.array(group[-1][1:3], dtype=float)
        for row in group:
            cmd = int(row[0])
            end = np.array(row[1:3], dtype=float)
            if cmd == 2:
                if len(group) != 1:
                    raise IR4CADError("circle must occupy its own loop")
                curves.append({"kind": "circle", "center": point(end), "radius": float(row[5] * factor)})
            elif cmd == 0:
                curves.append({"kind": "line", "start": point(start), "end": point(end)})
            else:
                mid, end = arc_points(start, row, quantized)
                curves.append({"kind": "arc", "start": point(start), "mid": point(mid), "end": point(end)})
            start = end
        loops.append({"role": "outer" if idx == 0 else "hole", "curves": curves})
    return loops


def decode_origin_revolve(block, feature_id, last, quantized, scale):
    """WHUCAD Rev with one verified sketch AbsoluteAxis selector (upstream CATIA branch)."""
    indices = np.where(block[:, 0] == 17)[0]
    if len(indices) != 1:
        raise IR4CADError("revolve requires one explicit origin-axis selector")
    split = int(indices[0])
    tail = block[split:-1]
    if len(tail) != 2 or int(tail[1, 0]) != 18:
        raise IR4CADError("nested revolve topology selection is unsupported")
    selection = tail[1, 29:33]
    if not np.array_equal(selection[:3], [0, 1, 0]) or selection[3] not in (1, 2):
        raise IR4CADError("revolve supports local AbsoluteAxis H/V, not backend edge indices")
    row = block[-1]
    angles = (row[6:9] / 256 * 2 - 1) * math.pi if quantized else row[6:9]
    origin = (row[9:12] / 256 * 2 - 1) * scale if quantized else row[9:12] * scale
    size = float(row[12] / 256 * 2 if quantized else row[12])
    x, n = map(np.asarray, plane_from_polar(*angles))
    axis = x if selection[3] == 1 else np.cross(n, x)
    a1, a2 = row[17:19] / 255 * 2 * math.pi if quantized else row[17:19] * math.pi / 180
    sweep = float(a1 - a2)
    if sweep <= 1e-10:
        sweep += 2 * math.pi

    def rotate(v):
        return (
            v * math.cos(a2) + np.cross(axis, v) * math.sin(a2) + axis * np.dot(axis, v) * (1 - math.cos(a2))
        )

    sketch_id = feature_id.replace("feature", "sketch")
    sketch = {
        "id": sketch_id,
        "kind": "sketch",
        "frame": {"origin": origin.tolist(), "x_axis": rotate(x).tolist(), "normal": rotate(n).tolist()},
        "loops": decode_profile(block[:split], size, scale, quantized),
    }
    index = int(row[19])
    if row[19] != index or index not in (0, 1, 2):
        raise IR4CADError("invalid revolve boolean")
    boolean = ("union", "cut", "intersect")[index]
    if last is None:
        if boolean != "union":
            raise IR4CADError("first revolve cannot cut/intersect a missing target")
        boolean = "new"
    feature = {
        "id": feature_id,
        "kind": "revolve",
        "profile": sketch_id,
        "target": last,
        "axis_origin": origin.tolist(),
        "axis_direction": axis.tolist(),
        "angle": sweep,
        "boolean": boolean,
    }
    from ..schema import Sketch, Revolve

    Sketch.model_validate(sketch)
    Revolve.model_validate(feature)
    return sketch, feature


def import_whucad(path, *, key="vec", encoding="quantized", scale=1.0, prefix=False):
    if encoding not in ("quantized", "continuous") or not math.isfinite(scale) or scale <= 0:
        raise IR4CADError("encoding must be quantized/continuous and scale must be positive")
    vec = load_vector(path, key)
    quantized = encoding == "quantized"
    operations, outputs, warnings = [], [], []
    pending = []
    last = None
    incomplete = False
    for row_index, row in enumerate(vec):
        cmd = int(row[0])
        if cmd == 5:
            if pending:
                raise IR4CADError("unexpected EOS inside unfinished feature block")
            if any(int(x[0]) != 5 for x in vec[row_index + 1 :]):
                raise IR4CADError("non-EOS commands after sequence terminator")
            break
        pending.append(row)
        if cmd not in FEATURES:
            continue
        block = np.asarray(pending)
        pending = []
        feature_id = f"feature_{len([o for o in operations if o['kind'] != 'sketch']) + 1:04d}"
        reason = None
        try:
            if incomplete:
                raise IR4CADError("depends on an unresolved earlier feature")
            if cmd == 8:
                sketch, feat = decode_origin_revolve(block, feature_id, last, quantized, scale)
                operations.extend([sketch, feat])
                last = feature_id
                continue
            if cmd not in (7, 9):
                raise IR4CADError(f"{COMMANDS[cmd]} needs CATIA topology/axis mapping; source rows preserved")
            if any(int(x[0]) not in {0, 1, 2, 6, cmd} for x in block):
                raise IR4CADError("unsupported spline or topology-based feature limits")
            r = row
            if int(r[15]) != 0 or int(r[16]) != 0:
                raise IR4CADError("only explicit OffsetLimit extents are supported")
            angles = (r[6:9] / 256 * 2 - 1) * math.pi if quantized else r[6:9]
            origin = (r[9:12] / 256 * 2 - 1) if quantized else r[9:12]
            size = float(r[12] / 256 * 2 if quantized else r[12])
            extent = r[13:15] / 256 * 2 - 1 if quantized else r[13:15]
            x, n = plane_from_polar(*angles)
            sketch_id = feature_id.replace("feature", "sketch")
            sketch = {
                "id": sketch_id,
                "kind": "sketch",
                "frame": {"origin": (origin * scale).tolist(), "x_axis": x, "normal": n},
                "loops": decode_profile(block[:-1], size, scale, quantized),
            }
            boolean_index = int(r[19]) if cmd == 7 else 1
            if cmd == 7 and (r[19] != boolean_index or boolean_index not in (0, 1, 2)):
                raise IR4CADError("invalid boolean operation")
            boolean = ("union", "cut", "intersect")[boolean_index]
            if last is None:
                if boolean != "union":
                    raise IR4CADError("first feature cannot cut or intersect a missing solid")
                boolean = "new"
            # CATIA Pocket cuts opposite the sketch normal (pad extrudes along it).
            forward, backward = map(float, extent * scale)
            if cmd == 9:
                forward, backward = backward, forward
            if min(forward, backward) < 0:
                low, high = sorted([-backward, forward])
                sketch["frame"]["origin"] = (
                    np.asarray(sketch["frame"]["origin"]) + np.asarray(n) * low
                ).tolist()
                forward, backward = high - low, 0.0
                warnings.append(
                    f"{feature_id}: signed source limits canonicalized into a shifted sketch frame"
                )
            feat = {
                "id": feature_id,
                "kind": "extrude",
                "profile": sketch_id,
                "target": last,
                "forward": forward,
                "backward": backward,
                "boolean": boolean,
            }
            # Validate feature before committing to the history.
            from ..schema import Sketch, Extrude

            Sketch.model_validate(sketch)
            Extrude.model_validate(feat)
            operations.extend([sketch, feat])
            last = feature_id
        except (IR4CADError, ValueError) as exc:
            reason = str(exc)
        if reason:
            if prefix:
                incomplete = True
                warnings.append(f"Stopped before row {row_index} ({COMMANDS[cmd]}): {reason}")
                break
            operations.append(
                {
                    "id": feature_id,
                    "kind": "unresolved",
                    "source_command": COMMANDS[cmd],
                    "reason": reason,
                    "source_rows": block.tolist(),
                }
            )
            incomplete = True
            last = feature_id
    else:
        if pending:
            raise IR4CADError("sequence ends with an incomplete feature block")
    if not operations or last is None:
        raise IR4CADError("no reconstructable feature found")
    outputs = [last]
    return CADDocument.model_validate(
        {
            "model_id": Path(path).stem,
            "source": {
                "dataset": "WHUCAD",
                "revision": UPSTREAM_REVISION,
                "path": str(Path(path).resolve()),
                "sha256": sha256(path),
                "encoding": encoding,
                "coordinate_scale_to_mm": scale,
                "scale_note": "Normalized source coordinates; original manufacturing units cannot be recovered.",
            },
            "operations": operations,
            "outputs": outputs,
            "partial": prefix and incomplete,
            "warnings": warnings,
        }
    )
