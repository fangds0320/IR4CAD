"""Geometric evaluation. No per-shape centering, scaling or ICP alignment."""

from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from .errors import IR4CADError


def relative_error(value, reference, eps=1e-12):
    return abs(value - reference) / max(abs(reference), eps)


def compare_properties(actual, reference):
    if actual.get("units") != reference.get("units"):
        raise IR4CADError("geometry units differ; use an explicit dataset scale")
    lo, hi = np.array(reference["bbox_min"]), np.array(reference["bbox_max"])
    diagonal = max(float(np.linalg.norm(hi - lo)), 1e-12)
    bbox_err = (
        max(
            float(np.linalg.norm(np.array(actual[k]) - np.array(reference[k])))
            for k in ("bbox_min", "bbox_max")
        )
        / diagonal
    )
    return {
        "volume_relative_error": relative_error(actual["volume"], reference["volume"]),
        "area_relative_error": relative_error(actual["area"], reference["area"]),
        "bbox_relative_error": bbox_err,
        "solid_count_match": actual["solid_count"] == reference["solid_count"],
        "valid": bool(actual["valid"] and reference["valid"]),
    }


def load_mesh(path):
    import trimesh

    mesh = trimesh.load(str(path), force="mesh", process=False)
    if not len(mesh.faces):
        raise IR4CADError(f"empty mesh: {path}")
    return mesh


def sample_surface(mesh, count, seed):
    rng = np.random.default_rng(seed)
    tri = np.asarray(mesh.triangles)
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2
    if not np.isfinite(area).all() or area.sum() <= 0:
        raise IR4CADError("mesh has no finite nonzero surface area")
    selected = tri[rng.choice(len(tri), size=count, p=area / area.sum())]
    a = np.sqrt(rng.random(count))
    b = rng.random(count)
    return (
        (1 - a[:, None]) * selected[:, 0]
        + (a * (1 - b))[:, None] * selected[:, 1]
        + (a * b)[:, None] * selected[:, 2]
    )


def point_distances(actual, reference):
    a, b = np.asarray(actual), np.asarray(reference)
    if a.ndim != 2 or b.ndim != 2 or a.shape[1] != 3 or b.shape[1] != 3 or not len(a) or not len(b):
        raise IR4CADError("point clouds must be nonempty N x 3")
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise IR4CADError("nonfinite point cloud")
    d1 = cKDTree(b).query(a)[0]
    d2 = cKDTree(a).query(b)[0]
    return {
        "chamfer_squared": float((np.mean(d1 * d1) + np.mean(d2 * d2)) / 2),
        "hausdorff_sampled": float(max(d1.max(), d2.max())),
    }


def compare_meshes(actual, reference, *, count=10000, seed=42):
    if count < 100:
        raise IR4CADError("use at least 100 surface samples")
    a, b = load_mesh(actual), load_mesh(reference)
    # Normalize distances using ONLY the reference bounding-box diagonal.
    diagonal = max(float(np.linalg.norm(b.bounds[1] - b.bounds[0])), 1e-12)
    m = point_distances(sample_surface(a, count, seed), sample_surface(b, count, seed + 1))
    m.update(
        {
            "chamfer_squared_normalized": m["chamfer_squared"] / diagonal**2,
            "hausdorff_sampled_normalized": m["hausdorff_sampled"] / diagonal,
            "sample_count": count,
            "seed": seed,
            "reference_diagonal": diagonal,
            "alignment": "none",
            "reference": str(Path(reference).resolve()),
        }
    )
    return m


def compare_shapes(actual, reference):
    """Properties and symmetric difference, in the original shared coordinate frame."""
    from .backends.cadquery_backend import statistics
    comparison = compare_properties(statistics(actual), statistics(reference))
    difference = abs(actual.cut(reference).Volume()) + abs(reference.cut(actual).Volume())
    comparison["symmetric_difference_relative_volume"] = difference / max(abs(reference.Volume()), 1e-12)
    return comparison


def compare_step_files(actual, reference):
    import cadquery as cq
    return compare_shapes(cq.importers.importStep(str(actual)).val(),
                          cq.importers.importStep(str(reference)).val())


def geometry_passes(comparison, tolerance=1e-6):
    import math
    keys = ("volume_relative_error", "area_relative_error", "bbox_relative_error",
            "symmetric_difference_relative_volume")
    return (comparison.get("valid") is True and comparison.get("solid_count_match") is True
            and all(isinstance(comparison.get(k), (int, float))
                    and math.isfinite(comparison[k]) and 0 <= comparison[k] <= tolerance for k in keys))
