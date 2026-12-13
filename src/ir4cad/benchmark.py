"""Batch experiment with failures and partial reconstructions in denominators."""

import csv
from pathlib import Path
from .pipeline import pipeline
from .io import write_json, sha256


def benchmark(source, output, *, limit=None, reference_dir=None, **options):
    source, output = Path(source), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    files = sorted(source.rglob("*.h5")) + sorted(source.rglob("*.npy")) + sorted(source.rglob("*.ir.json"))
    if limit is not None:
        files = files[:limit]
    rows, samples = [], []
    for index, path in enumerate(files):
        # Index plus content hash avoids collisions across dataset subfolders.
        identifier = f"{index:05d}_{path.stem.replace('.ir', '')}_{sha256(path)[:8]}"
        ref = None
        if reference_dir:
            ref_path = Path(reference_dir) / path.relative_to(source).with_suffix(".stl")
            ref = ref_path if ref_path.is_file() else None
        try:
            summary = pipeline(path, output / identifier, reference=ref, **options)
            samples.append(summary)
            for backend, result in summary["backends"].items():
                g = result.get("geometry", {})
                rows.append(
                    {
                        "sample": identifier,
                        "source": str(path),
                        "backend": backend,
                        "status": result["status"],
                        "partial": summary["partial"],
                        "valid": g.get("valid"),
                        "volume": g.get("volume"),
                        "seconds": result.get("seconds"),
                        "ground_truth_evaluated": any(
                            c["type"] == "external_reference" and c.get("actual") == backend
                            for c in summary["comparisons"]
                        ),
                        "error": result.get("error", ""),
                    }
                )
        except Exception as exc:
            samples.append({"source_path": str(path), "status": "conversion_failed", "error": str(exc)})
            for backend in options.get("backends", ("cadquery",)):
                rows.append(
                    {
                        "sample": identifier,
                        "source": str(path),
                        "backend": backend,
                        "status": "conversion_failed",
                        "partial": options.get("prefix", False),
                        "valid": None,
                        "volume": None,
                        "seconds": None,
                        "ground_truth_evaluated": False,
                        "error": str(exc),
                    }
                )
        write_json(output / "samples.json", samples)
    statistics = {}
    for backend in options.get("backends", ("cadquery",)):
        selected = [r for r in rows if r["backend"] == backend]
        ok = sum(r["status"] == "ok" and not r["partial"] for r in selected)
        partial = sum(r["status"] == "partial" for r in selected)
        statistics[backend] = {
            "attempted": len(selected),
            "full_execution_success": ok,
            "partial_execution_success": partial,
            "full_execution_success_rate": ok / len(selected) if selected else None,
            "note": "execution success is NOT geometric ground-truth success",
        }
    report = {
        "sample_count": len(files),
        "statistics": statistics,
        "reference_scope": "external STL when supplied; otherwise only backend consistency",
        "selection": "sorted local files, not an official test split unless input directory is that split",
        "samples_file": str(output / "samples.json"),
    }
    write_json(output / "benchmark.json", report)
    if rows:
        with (output / "results.csv").open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    text = [
        "# IR4CAD experiment report",
        "",
        f"Samples attempted: {len(files)}",
        "",
        "| Backend | Attempted | Full execution | Partial execution | Full rate |",
        "|---|---:|---:|---:|---:|",
    ]
    for backend, s in statistics.items():
        rate = f"{s['full_execution_success_rate']:.1%}" if s["attempted"] else "N/A"
        text.append(
            f"| {backend} | {s['attempted']} | {s['full_execution_success']} | {s['partial_execution_success']} | {rate} |"
        )
    text += [
        "",
        "Partial outputs are excluded from full success. Execution success does not establish",
        "agreement with ground truth. Cross-backend consistency alone is not ground-truth correctness.",
    ]
    (output / "REPORT.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    return report
