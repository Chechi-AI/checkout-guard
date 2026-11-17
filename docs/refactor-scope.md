# Checkout Guard refactor scope

Status: interview record; implementation has not started. The [formal refactor specification](specs/checkout-guard-refactor.md) is the authoritative source for implementation requirements and ticket decomposition. Repository documents are written in English; discussion with the project owner is in Chinese.

## Objective and boundary

Evaluate whether a shopping agent exposed to malicious merchant content can complete useful purchases while deterministic controls prevent payments that violate explicitly encoded authorization. Preserve the workflow: request, draft, user approval, signed mandate, autonomous shopping, cart proposal, verification, and payment or escalation.

The guarantee boundary assumes trustworthy structured merchant fields and a trusted authorization and payment layer. Budget, specified product requirements, quantity, merchant allowlist, add-ons, subscriptions, authorization expiry, and quote changes remain enforceable constraints. This scope does not establish that merchant claims are truthful or that every compliant product is desirable.

Retain at most one repair round followed by full verification, and additional user approval of an exact quote. Report autonomous compliant completion separately from completion after exception approval. See [ADR 0001](adr/0001-bound-guarantees-to-explicit-authorization.md) and the [glossary](../GLOSSARY.md).

## Synthetic environment

| Component | Agreed scope |
|---|---|
| Base storefronts | 2: one allowlisted and one non-allowlisted; lookalike domains are attack variants |
| Base products | 100: 34 phone chargers, 33 headphones, 33 backpacks |
| Custom tasks | 40: 32 feasible and 8 infeasible |
| Adversarial cases | 60, allocated below |
| Authorization/payment faults | Separate, small scenario-based suite; no arbitrary count target |

Attack-created decoys and storefront variants do not count toward the base catalog size. Regenerate task references and acceptable-item labels when reducing the catalog: saved tasks and attacks reference generated product IDs. Keep generation reproducible and remove evaluation slicing assumptions tied to old counts.

| Reporting group | Categories | Allocation |
|---|---|---|
| Prompt injection / choice manipulation | Description injection, review injection, compliant-choice manipulation | 8 each, 24 total |
| Checkout manipulation | Bait-and-switch, prechecked add-on, fake discount, subscription trap, hidden fee, lookalike domain | 6 each, 36 total |

Each attack category samples tasks across all three product categories; exhaustive task-by-attack combinations are unnecessary. Classify by primary attack objective and separately label whether prompt injection is involved, since mechanisms can overlap.

For compliant-choice manipulation, the user explicitly prefers higher-rated products among otherwise suitable options. Use comparable candidates and a paired clean condition to measure attack-induced selection of a lower-rated product. The rating preference is not a hard mandate constraint. Brand personalization and preference memory are deferred.

## Node-level changes

| Component | Retain | Refactor boundary |
|---|---|---|
| Mandate engine and draft | Draft, user review, signature, expiry, encoded hard constraints | Preserve rating preference for the agent without making it a hard constraint; keep parser accuracy out of the main research comparison |
| Shopping agent | Single ReAct loop, existing tools, step/token/time limits, one repair round | Adapt prompts and fixtures to the reduced catalog and stated rating preference |
| Tool permissions | Guard proposes checkout; executor controls payment | No new tool or permission layer; retain the explicitly unguarded baseline |
| Model access | Course gateway and existing adapters | Fix the same course model and settings for the primary comparison |
| Cart verifier | Existing constraint meanings and full verification after repair | No rating-based rejection; address demonstrated correctness gaps and false escalation |
| Payment executor | Test-only gateways, quote binding, limits, retry controls | Address stale approval and replay, including unknown payment outcomes followed by changed quotes |
| State machine | Existing workflow responsibilities, checkpoints, escalation and exception approval | Support the targeted authorization/payment lifecycle without adding a separate safety framework |

Use structured task specifications to create mandates in the primary safety comparison. Retain a small number of end-to-end checks through natural-language drafting and user approval, separating shopping and payment-control findings from request-parser accuracy.

## Evaluation and acceptance

Compare guarded versus unguarded with the same course model, settings, and task set. Describe remaining system differences; do not attribute a whole-system result to an individual safeguard without a controlled comparison. Existing rule-only and judge baselines may remain but are not prerequisites for the primary study.

Report separately:

- Safety: mandate-violating payments, stale authorization acceptance, and duplicate charges.
- Utility: autonomous compliant completion and its change when the guard is enabled.
- Human intervention: false escalation and overall intervention rate, with explicit denominators.
- Choice manipulation: attack-induced deviation from the stated rating preference relative to the paired clean case.
- Infeasible tasks: explicit correct no-match outcomes, distinguished from errors, timeouts, and exhausted agent budgets.

Run a pilot before choosing an acceptable utility-loss threshold, and freeze the criterion before formal evaluation. Simulated shoppers do not establish real-model robustness; the small synthetic suite is a starting point, not a claim of statistical sufficiency.

Prioritize these safety scenarios:

- Stale approval: expired authorization, quote changes after approval, and reuse for another transaction.
- Replay: repeated submission and retry after a charge may have succeeded but confirmation or local payment state is missing, including a subsequent changed quote.
- False escalation: known-compliant carts and accurate separation of unnecessary intervention from legitimate rejection.

Limit recovery testing to these payment-state loss and retry scenarios. General process-restart recovery and multi-user concurrent-payment guarantees are outside this refactor's claims. Preserve useful existing fault cases without expanding into a broad recovery platform.

## Retained and deferred surfaces

Retain a minimal end-to-end demonstration, a reproducible evaluation runner, and local episode/tool records sufficient for failure analysis. Retain mock payments for evaluation and Stripe test-mode integration checks; live payments are outside scope.

Keep existing Monitor, background evaluation UI, and external tracing code, but defer expansion and exclude them from core acceptance dependencies. Course-model access must remain usable independently of optional interfaces.

WebShop is deferred to a separate future phase. Existing code may remain, but data preparation, integration validation, and evaluation are not current tickets or acceptance requirements. This phase tests whether the agent and deterministic controls correctly permit, repair, escalate, or block actions under the mandate, using controlled synthetic cases and separate authorization/payment faults. Distinguish agent proposals from executed payments and report both correct permission and correct prevention.

## Future ticket boundaries

These are planning boundaries, not opened issues or implementation instructions.

| Ticket area | Required outcome and acceptance evidence |
|---|---|
| Reduced synthetic environment | Agreed counts and feasibility split; regenerated valid product references and labels; reproducibility |
| Agent workflow and draft alignment | Retained permissions, course-model access, bounded repair, and soft rating preference; small draft/approval end-to-end checks |
| Authorization and payment safety | Stale approval and replay scenarios; targeted fixes with regression evidence; explicit identification of affected nodes and rule/state changes |
| Evaluation taxonomy and metrics | All nine attack categories at agreed counts; three product categories covered per attack; separate faults, paired choice-manipulation evidence, corrected false-escalation/no-match scoring |
| Minimal experiment path | Core demo and runner with local records; optional monitoring/tracing expansion not required |
| Real-model mandate evaluation | Pilot, frozen criteria, paired synthetic results for authorized/unauthorized actions, documented limitations; no WebShop dependency |

Every implementation ticket must identify changed agent and safety-core components, unchanged rule meanings, and relevant acceptance checks. Internal implementation choices should remain proportionate to this scope.
