# IR4CAD 0.1 representation

A CADDocument is a validated ordered construction history (JSON). `schema_version` is `0.1`,
coordinates are mm, angles are radians. This is a scoped research format, not a universal CAD standard.

- `source` records dataset revision, SHA-256 and source encoding.
- `sketch`: orthonormal frame (`origin`, `x_axis`, `normal`), closed loops, line/arc/circle curves.
  One outer profile with optional inner loops. Arc uses start/mid/end to preserve sweep.
- `extrude`: references earlier sketch, `forward` and `backward` lengths along the frame normal,
  and `new|union|cut|intersect` with explicit prior solid target.
- `revolve`: references sketch, world axis origin/direction, radians, boolean and target.
  Supports WHUCAD H/V AbsoluteAxis selectors; other source topology axes remain unresolved.
- `fillet|chamfer`: target and geometric edge predicate. Present in IR/backends; WHUCAD
  index-based selection cannot safely map to this predicate without topology matching.
- `unresolved`: records original WHUCAD rows and failure reason. A document containing this
  cannot be counted as fully reconstructed. `--prefix` emits only a supported prefix and marks
  it `partial` explicitly.
- `outputs` names the final solids. Dependencies refer only to earlier operations. Duplicate IDs,
  missing targets, malformed frames, open loops and invalid parameters are schema errors.

Generate machine-readable JSON Schema with `ir4cad schema --output docs/ir.schema.json`.

## WHUCAD source interpretation

This implementation pins WHUCAD revision `87c85a74d233115b85a4aaef95b5b301038d6025`:
`cadlib/macro.py` for command IDs and 33 columns; `CAD_Class.py` for reverse quantization,
sketch normalization and profile reconstruction; `Geometry_utils.py` for polar frames/arc sweeps;
`Catia_utils.py` for CATIA feature semantics. See THIRD_PARTY_NOTICES.md.

Quantized values are recovered per upstream code. `sketch_size` is `value / 256 * 2`;
profile coordinates are transformed as `(coord - 128) * sketch_size / 95` (because
`256/2 * 0.75 - 1 = 95`). Frame origins use `value / 256 * 2 - 1`. Angles use
`(value / 256 * 2 - 1) * pi`; extrusion limits likewise use `value / 256 * 2 - 1`.
`--scale` is an explicit multiplier from normalized source length to millimetres.
No original machining units can be inferred from a normalized vector.

Supported import: Line, Arc, Circle, SOL, EOS, simple `Ext` and `Pocket` with
`OffsetLimit` and no CATIA topology references. Signed source limits are
canonicalized into a shifted sketch plane plus nonnegative extrusion length,
preserving the swept interval between `-extent_two` and `extent_one`.
Local-origin H/V-axis Revolve is supported with upstream 255-bin angle decoding.
Advanced CATIA face/edge selectors, non-offset extents, splines, other revolve axes, Shell,
Chamfer, Fillet, Draft, Mirror, Hole and Groove remain unresolved until each has a
verified geometric signature or native mapping. On a full import, unresolved operations
are preserved in source order and mark subsequent dependent operations unresolved.
A failed sample remains a failure in benchmark denominators.

IR is not the original physical size of a WHUCAD dataset model unless you provide the
source scaling and registration. Cross-backend agreement alone is not agreement with
an independently reconstructed official WHUCAD model.
