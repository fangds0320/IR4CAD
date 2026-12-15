# Development

Use the project .venv and D-drive workspace. Install `.[cad,dev]` in a new checkout and provide FreeCAD for its integration tests.

- `schema.py`: strict portable source history.
- `importers/whucad.py`: pinned source decoder; unsupported operations remain explicit.
- `codegen/neutral.py`: normalized steps and locked-parameter validation.
- `codegen/cadquery.py`, `freecad.py`: deterministic program emitters.
- `codegen/verify.py`: subprocess execution, artifact persistence and direct-backend comparison.
- `agents/llm.py`: optional proposal/review roles, dependency validation and BREP gate.
- `pipeline.py`: accepted candidate outputs or explicit rule fallback.
- `experiments.py`, `experiment_report.py`, `experiment_analysis.py`: frozen protocol and per-suite analysis.

Run `python -m pytest -q` and `python -m ruff check src tests scripts`. Tests cover both generated backends, actual native parameter edits, JSON planning, fallback, strict geometry mismatches, limited STEP inverse and metric semantics. FreeCAD tests skip if the runtime is absent.

Do not claim generic topology matching or industrial COM support. Do not count mock-model tests as LLM experiments. Keep old frozen evidence outside the active result directory, and use a new output path after changing source.
