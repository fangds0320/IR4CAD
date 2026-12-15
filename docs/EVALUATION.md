# Evaluation protocol

1. Freeze sample selection, source hashes, runtime versions, scale, metric seed and tolerances. Preserve all attempted samples, including failures and missing references.
2. Count separately: input unavailable; decode failure or unresolved operations; reconstruction failure; invalid solid; valid solid but reference mismatch; reference not evaluated; reference passed. Group by suite/mode, stratum and backend.
3. Full execution and valid solids do not prove reference accuracy. STEP comparisons require valid solids, matching solid count, finite volume/area/bbox errors and symmetric difference below thresholds. End-to-end reference pass rate uses all attempts as denominator. Missing reference is not a pass and is not itself a shape mismatch.
4. Compare in original shared coordinates. No independent centering, scaling or ICP. WHUCAD normalized coordinates map to declared mm via scale; original manufacturing dimensions cannot be inferred.
5. Sampled mesh Chamfer/Hausdorff has nonzero self-distance. Record seeds and sample counts; do not confuse a sampled surface metric with exact geometry equivalence.
6. LLM candidates are constrained JSON plans, deterministically compiled and actually executed. Keep proposals, acceptance decisions, script, STEP/STL, native file and logs. Final accepted outputs must point to those candidate artifacts. Rejection falls back visibly to the rule backend. This gate checks agreement with the rule baseline, not independent truth.
7. Live model comparisons require provider/model/version/usage plus the same input samples. Mock-client tests prove control flow only. No live model result is currently claimed.
8. Native edit tests must create dedicated fresh files; never mutate a frozen experiment model. Numeric before/after volume assertions are required.

Current protocol: experiments/current. Runtime outputs: runs/current. This is an explicitly disclosed regression on the prior selection; test IDs were already inspected. Further method optimization should use validation, with a newly declared holdout for unseen evaluation.

CadQuery and FreeCAD share the OCCT ecosystem. Native history is available in FreeCAD; matching shape alone does not prove original constraints or feature-history recovery. Advanced WHUCAD topology selections and industrial COM remain outside supported scope.
