# Experiment protocol

1. Select a declared dataset split and version. For the bundled convenience samples,
   `data/whucad_samples/manifest.json` records upstream file hashes; those first files
   are not a statistically representative benchmark. Download the full dataset separately.
2. Freeze the IR schema, source `--scale`, backend versions, raster tessellation and
   `--mesh-samples`/seed. Use identical source paths/coordinate systems across runs.
3. For every sample count conversion failures, unresolved feature blocks, backend
   execution failures and completed outputs. Report **full execution success** with all
   attempted inputs in the denominator. Partial reconstruction is a separate metric.
4. Report geometry validity, solid count, volume, area and axis-aligned bounds in mm.
   Cross-backend comparisons measure consistency, not correctness.
5. If independently reconstructed reference STL meshes exist, pass `--reference-dir`
   (same relative paths and coordinate frame). Measure sampled symmetric squared
   Chamfer and sampled Hausdorff. Independent finite surface sampling has a nonzero
   Chamfer floor even for identical surfaces. Report sample count and seed; inspect
   example meshes. Do not compare a normalized unit mesh to unscaled physical geometry.
6. For study design, compare a deterministic rule baseline against optional LLM and
   two-role modes on the same samples, using the same model, backend and sampling settings.
   Record token usage and model/version; API costs vary. The two-role mode is an
   actual pair of LLM calls; deterministic pipeline modules are not misreported as agents.
7. For cross-platform editing, open FreeCAD `.FCStd` and change a feature's length.
   CadQuery `.step` is geometry exchange with no native editable feature history.

Benchmarks write `results.csv`, `benchmark.json`, `samples.json` and `REPORT.md`.
The local dashboard reads run summaries. Individual `run` files retain IR, execution
trace, geometry, provenance, logs and optional external reference comparisons.

Known validity limits: upstream WHUCAD vectors can encode CATIA B-Rep selections that
cannot be carried across platforms by their numeric indexes. Resolving these requires
geometric correspondence matching; first-pass IR intentionally fails rather than guessing.


## Frozen undergraduate thesis run

The executable protocol, official split, fixed balanced sampling manifest, thresholds,
per-sample evidence, generated report, and plots are in `experiments/thesis_v1/`
and `runs/thesis_v1/`. Start with `experiments/thesis_v1/实验说明.md` and the generated
`experiments/thesis_v1/results/REPORT.md`. The test set has been evaluated once in
this local thesis_v1 run. Do not tune on it and present it again as an unseen test;
future changes require validation-first development and a newly declared holdout.
