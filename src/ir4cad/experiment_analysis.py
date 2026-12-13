"""Layered failure analysis and tail-risk sample listing for the thesis report.

Two questions the plain aggregate table cannot answer:

1. *Where* does the pipeline fail? A single "failed" count hides that decoder
   failures (topology the decoder refuses), reconstruction failures (OCCT
   refuses or crashes) and geometric-equivalence failures (builds fine but
   differs from the reference) are different layers with different causes. This
   module separates them into a drop-off funnel per stratum and backend.
2. *Why* is FreeCAD's P95 symmetric difference worse than CadQuery's? An
   average hides a few bad samples. This module lists the FreeCAD samples
   sitting in the high tail of the symmetric-difference distribution with their
   measured components, so each outlier can be inspected individually.

Outputs are written next to the other report CSVs; nothing here executes a
backend.
"""

import math
from collections import Counter, defaultdict

LAYERS = ("decode", "reconstruct", "geometry")


def _funnel(rows):
    funnel = defaultdict(lambda: {"attempted": 0, "decoded": 0, "reconstructed": 0, "geometrically_valid": 0})
    for row in rows:
        key = (row["stratum"], row["backend"])
        bucket = funnel[key]
        bucket["attempted"] += 1
        bucket["decoded"] += row["worker_status"] != "not_run" and not row.get("decode_failed", False)
        bucket["reconstructed"] += row["full_execution"]
        bucket["geometrically_valid"] += row["valid_full"]
    result = []
    for (stratum, backend), bucket in sorted(funnel.items()):
        attempts = bucket["attempted"]
        result.append(
            {
                "stratum": stratum,
                "backend": backend,
                **bucket,
                "decode_failure_rate": _rate(bucket["attempted"] - bucket["decoded"], attempts),
                "reconstruct_failure_rate": _rate(bucket["decoded"] - bucket["reconstructed"], attempts),
                "geometry_failure_rate": _rate(bucket["reconstructed"] - bucket["geometrically_valid"], attempts),
                "end_to_end_rate": _rate(bucket["geometrically_valid"], attempts),
            }
        )
    return result


def _rate(count, total):
    return count / total if total else math.nan


def _layer_of(row):
    if row["worker_status"] == "not_run":
        return "source_unavailable"
    if row.get("decode_failed", False):
        return "decode"
    if not row["full_execution"]:
        return "reconstruct"
    if not row["valid_full"]:
        return "geometry"
    return "ok"


def _layer_breakdown(rows):
    counts = defaultdict(Counter)
    for row in rows:
        counts[(row["stratum"], row["backend"])][_layer_of(row)] += 1
    detail = []
    for (stratum, backend), counter in sorted(counts.items()):
        base = {"stratum": stratum, "backend": backend, "samples": sum(counter.values())}
        for layer in ("ok",) + LAYERS + ("source_unavailable",):
            base[layer] = counter.get(layer, 0)
        detail.append(base)
    return detail


def _failure_reasons(rows):
    reasons = Counter()
    for row in rows:
        if row["full_execution"]:
            continue
        bucket = (row["stratum"], row["backend"], _layer_of(row), row["failure_category"] or row["backend_status"])
        reasons[bucket] += 1
    return [
        {"stratum": key[0], "backend": key[1], "layer": key[2], "category": key[3], "count": count}
        for key, count in reversed(sorted(reasons.items(), key=lambda item: item[1]))
    ]


HIGH_TAIL_QUANTILE = 0.95


def _high_tail(comparisons, backend="freecad", metric="symmetric_difference_relative_volume"):
    """Samples above the P95 of this backend's own symmetric-difference distribution."""
    pool = [
        c for c in comparisons
        if c["backend"] == backend and c["full_execution"] and metric in c
        and isinstance(c[metric], (int, float)) and not math.isnan(c[metric])
    ]
    if not pool:
        return [], None
    values = sorted(c[metric] for c in pool)
    index = (len(values) - 1) * HIGH_TAIL_QUANTILE
    lower = math.floor(index)
    upper = math.ceil(index)
    threshold = values[lower] + (values[upper] - values[lower]) * (index - lower)
    members = [c for c in pool if c[metric] >= threshold]
    return members, threshold


def _tail_rows(members, threshold):
    rows = []
    for c in members:
        rows.append(
            {
                "id": c["id"],
                "stratum": c["stratum"],
                "reference_type": c["type"],
                "symmetric_difference_relative_volume": c.get("symmetric_difference_relative_volume"),
                "volume_relative_error": c.get("volume_relative_error"),
                "bbox_relative_error": c.get("bbox_relative_error"),
                "hausdorff_sampled_normalized": c.get("hausdorff_sampled_normalized"),
                "chamfer_squared_normalized": c.get("chamfer_squared_normalized"),
                "threshold_p95": threshold,
                "multiple_of_p95": (
                    c["symmetric_difference_relative_volume"] / threshold if threshold else None
                ),
            }
        )
    return sorted(rows, key=lambda r: -(r["symmetric_difference_relative_volume"] or 0))


def _tail_explanation(rows):
    if not rows:
        return "no FreeCAD symmetric-difference samples were available for a tail analysis"
    worst = rows[0]
    dominant = []
    for key, label in (
        ("bbox_relative_error", "bounding-box divergence (translation/scale mismatch)"),
        ("volume_relative_error", "volume divergence (lost or extra solid)"),
        ("hausdorff_sampled_normalized", "surface wander (sampled Hausdorff dominates)"),
    ):
        if worst.get(key) is not None:
            dominant.append((worst[key], label))
    if not dominant:
        return f"{len(rows)} FreeCAD samples sit at or above the P95 symmetric difference ({worst['threshold_p95']:.4g})"
    top = max(dominant)
    return (
        f"{len(rows)} FreeCAD samples are at or above P95 = {worst['threshold_p95']:.4g}. "
        f"The worst sample {worst['id']} is {worst['multiple_of_p95']:.2f}x P95 and its largest component is "
        f"{top[1]} ({top[0]:.4g}). Check that sample's boolean history before treating it as a FreeCAD defect."
    )


def analyze(rows, comparisons, backend="freecad"):
    """Bundle the layered failure funnel with the FreeCAD high-tail listings."""
    tail_members, threshold = _high_tail(comparisons, backend=backend)
    tail_rows = _tail_rows(tail_members, threshold)
    return {
        "funnel": _funnel(rows),
        "layer_breakdown": _layer_breakdown(rows),
        "failure_reasons": _failure_reasons(rows),
        "high_tail": {
            "backend": backend,
            "metric": "symmetric_difference_relative_volume",
            "quantile": HIGH_TAIL_QUANTILE,
            "threshold": threshold,
            "count": len(tail_rows),
            "samples": tail_rows,
            "explanation": _tail_explanation(tail_rows),
        },
    }