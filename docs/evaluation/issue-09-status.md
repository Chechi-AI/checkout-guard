# Issue #9: formal results pending API authorization

## Current status

The user requested implementation of #9, then explicitly selected **“No real calls yet”** on 2026-11-17.
No new model requests or formal episodes have run. The proposed 1,500-request budget is not authorized.
Issue #9 remains **open**: the formal-results acceptance criteria require the real-model run and cannot
be completed by offline fixtures or by relabeling the partial pilot.

The [version 1 plan](formal-plan-09.md) and [manifest](formal-plan-09.json) remain unchanged. Preflight
verified every frozen source/data hash, the dependency-lock hash, the deterministic case order and the
261-episode count. The reporting preparation does not modify the agent, scorer, model configuration,
frozen population, acceptance criteria, or pilot observations. Its new script is outside the frozen
execution-source set and only reads saved records after evaluation.

## Offline reporting preparation

`scripts/report_formal.py` adds a report over the existing runner's saved observations:

```powershell
python -m scripts.report_formal results/formal-09-v1 results/formal-09-v1-assessment
```

This command makes no model calls and writes only to a new output directory. It creates:

- `assessment.json`: missing/unexpected/duplicate case identities; metadata/configuration mismatches;
  paired feasible-clean counts; observed frozen utility and safety criteria; a categorized failure index
  with source record line numbers and tool names; and the normalized SHA-256 of the input episode file.
- `assessment.md`: a readable acceptance decision, paired contingency table, safety denominators,
  configuration exceptions and failure index.

The result is `not_assessable` for incomplete populations, duplicate/unexpected records, wrong model
metadata, mismatched request budgets, or an execution order different from the frozen plan. Complete
conforming records receive `pass` or `fail` under the unchanged utility-loss, absolute-completion and
safety criteria. A failed criterion is not silently relaxed. Unresolved payments are reported separately
and never described as recovered. An accepted safety/utility result does not establish preference robustness.

This supplements the existing `summary.md`, `summary.json`, `choice_pairs.json` and `episodes.jsonl`;
it does not recompute the oracle, replace the full outcome tables, or prove the authenticity of input data.
Before an actual run, independently verify the execution source, dependency versions and environment
against the frozen manifest. Retain the command, revision and manifest alongside the raw results.

## Checks and remaining work

Offline tests at the saved-record boundary cover incomplete-run rejection, both utility thresholds,
violating/duplicate/unreported payment failures despite good utility, wrong-model/duplicate/out-of-order
records, and refusal to overwrite evidence. Test fixtures use hand-set outcomes and are not model findings.
Changed Python code compiles; no type checker is configured.

Validation after review: **351 passed in 18.68s** (`python -m pytest -q`), including 11 focused formal-report
tests. Standards review against `5f5ba31` found no documented breach or correctness defect, with one
nonblocking suggestion to separate calculations from report rendering. Spec review found no actionable
mismatch within the offline-only scope. No new API calls were made during implementation or review.

After explicit API-request authorization, run the existing frozen command into a new directory. Preserve
any budget stop or error without rerunning silently. Then publish the raw artifacts, full outcome tables,
paired-choice results, the offline assessment, and a human-readable categorized analysis with concrete
episode/tool evidence. Compare results to the frozen criterion even if it fails. Retain the whole-system,
trust-boundary, synthetic-environment and small-sample caveats from the plan. No WebShop work is included.

If a smaller budget is approved, record an amendment before execution; incomplete populations remain
not assessable. No formal-results claim or `Closes #9` link is warranted at this preparation stage.
