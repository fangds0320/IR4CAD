# Architecture

`importers.whucad`: pinned source decoder and command audit. `schema`: portable,
strictly validated representation. `agents.llm`: optional structured LLM conversion
and independent review with provenance guards. `backends.cadquery_backend`: headless
OCCT baseline. `backends.freecad_runtime`: native parametric FreeCAD objects using its
own bundled Python. `metrics`: reproducible property and sampled mesh comparisons.
`pipeline` and `benchmark`: orchestration and denominators. `server`: read-only local
result viewer. Importers/backend adapters can be replaced without changing IR.

The rule mode is the reproducible core. LLM mode is optional, requires a configured
OpenAI-compatible chat completions provider, and transmits the decoded sample to that
provider. Do not put proprietary CAD data in prompts without authorization.
Model-returned data is schema-validated and never executed as Python. Only locally
implemented backend operations run. LLM numerical changes require independent
reference meshes to establish improvement; passing schema checks alone is insufficient.

## Adding a backend

Implement a deterministic `run_backend` branch. Input: CADDocument v0.1; output:
`backend_result.json`, `geometry.json`, `trace.json`, STEP, STL and optionally a native
feature document. Fail with clear unsupported operation errors, do not flatten feature
history silently. State `editable_native_history` accurately and include backend version.
Add integration tests against analytic and WHUCAD real samples. Confirm that a second
backend's agreement is not being used as a reference-ground-truth success claim.

## Reproducibility

Repository does not vendor external datasets, commercial CAD, Python virtualenvs or
FreeCAD binaries. `fetch` pins a small upstream subset; full WHUCAD folders should be
downloaded directly from the upstream source. API credentials belong in environment
variables, never in the repository or results logs. Standard tests: `pytest -q`;
`ruff check src tests`. Time-consuming model training is not part of this project.
