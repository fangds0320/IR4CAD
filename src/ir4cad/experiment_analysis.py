"""Failure attribution: execution validity is not reference accuracy.

Every aggregate is stratified by suite (including mode), stratum and backend.
Missing/unavailable references remain visible, never silently counted as correct.
"""
import math
from collections import Counter, defaultdict


def _reference_state(row):
    if row.get("step_evaluated"):
        return "passed" if row.get("step_brep_pass") else "failed"
    if row.get("analytic_evaluated"):
        return "passed" if row.get("analytic_pass") else "failed"
    return "not_evaluated"


def _layer_of(row):
    if row.get("worker_status") in ("not_run", "data_unavailable"):
        return "source_unavailable"
    if row.get("decode_failed") or row.get("decode_status") in ("failed", "unresolved"):
        return "decode"
    if row.get("decode_status", "unknown") != "decoded":
        return "unknown"
    if not row.get("full_execution"):
        return "reconstruct"
    if not row.get("valid_full"):
        return "invalid_geometry"
    return {"passed": "ok", "failed": "reference_mismatch",
            "not_evaluated": "reference_not_evaluated"}[_reference_state(row)]


def _rate(n, total):
    return n / total if total else None


def analyze(rows, comparisons, backend="freecad"):
    groups = defaultdict(list)
    for row in rows:
        groups[(row.get("suite", "unknown"), row["stratum"], row["backend"])].append(row)
    funnel, layers, reasons = [], [], []
    for (suite, stratum, name), members in sorted(groups.items()):
        n = len(members)
        counter = Counter(_layer_of(r) for r in members)
        base = {"suite": suite, "stratum": stratum, "backend": name}
        decoded = sum(r.get("decode_status") == "decoded" and not r.get("decode_failed") for r in members)
        reconstructed = sum(bool(r.get("full_execution")) for r in members)
        valid = sum(bool(r.get("valid_full")) for r in members)
        passed = sum(bool(r.get("valid_full")) and _reference_state(r) == "passed" for r in members)
        failed = sum(bool(r.get("valid_full")) and _reference_state(r) == "failed" for r in members)
        evaluated = passed + failed
        funnel.append({**base, "attempted": n, "decoded": decoded, "reconstructed": reconstructed,
                       "geometrically_valid": valid, "reference_evaluated": evaluated,
                       "reference_passed": passed, "reference_failed": failed,
                       "valid_reference_not_evaluated": valid - evaluated,
                       "decode_unknown": counter["unknown"],
                       "decode_failure_rate": _rate(counter["decode"], n),
                       "reconstruct_failure_rate": _rate(counter["reconstruct"], n),
                       "invalid_geometry_rate": _rate(counter["invalid_geometry"], n),
                       "reference_failure_rate": _rate(failed, n), "end_to_end_rate": _rate(passed, n)})
        layers.append({**base, "samples": n, **dict(counter)})
        counts = Counter((_layer_of(r), r.get("failure_category") or r.get("backend_status", ""))
                         for r in members if _layer_of(r) != "ok")
        reasons.extend({**base, "layer": layer, "category": category, "count": count}
                       for (layer, category), count in sorted(counts.items()))
    pools = defaultdict(list)
    metric = "symmetric_difference_relative_volume"
    for c in comparisons:
        value = c.get(metric)
        if (c.get("backend") == backend and c.get("full_execution")
                and c.get("type") == "official_step_reference"
                and isinstance(value, (int, float)) and math.isfinite(value)):
            pools[(c.get("suite", "unknown"), c["stratum"])].append(c)
    tails, thresholds = [], []
    for (suite, stratum), pool in sorted(pools.items()):
        values = sorted(c[metric] for c in pool)
        index = (len(values)-1) * .95
        low, high = math.floor(index), math.ceil(index)
        threshold = values[low] + (values[high]-values[low]) * (index-low)
        thresholds.append({"suite": suite, "stratum": stratum, "n": len(pool), "p95": threshold})
        # An all-zero distribution has no erroneous tail.
        for c in pool:
            if c[metric] <= 0 or c[metric] < threshold:
                continue
            tails.append({"suite": suite, "stratum": stratum, "id": c["id"],
                          "reference_type": c["type"], metric: c[metric],
                          "volume_relative_error": c.get("volume_relative_error"),
                          "bbox_relative_error": c.get("bbox_relative_error"),
                          "hausdorff_sampled_normalized": c.get("hausdorff_sampled_normalized"),
                          "threshold_p95": threshold,
                          "multiple_of_p95": c[metric]/threshold if threshold > 0 else None})
    return {"funnel": funnel, "layer_breakdown": layers, "failure_reasons": reasons,
            "high_tail": {"backend": backend, "metric": metric, "quantile": .95,
                          "threshold": None, "thresholds": thresholds, "count": len(tails), "samples": tails,
                          "explanation": "P95 is computed separately per suite and stratum using official STEP "
                          "comparisons only. Small-N tails are descriptive, not evidence of a backend defect."}}
