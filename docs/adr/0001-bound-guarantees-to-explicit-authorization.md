---
status: accepted
---

# Bound safety guarantees to explicit authorization

Checkout Guard retains a single shopping agent surrounded by deterministic authorization, verification, and payment controls. Under stated trust assumptions, safety claims cover explicitly encoded purchase constraints; compliant choices manipulated toward lower-rated products are evaluated separately as utility failures, rather than expanding the verifier into a preference judge.

Retain one bounded repair round and exact-quote exception approval, distinguishing autonomous compliant completion from completion after additional user authorization. Concentrate safety changes on stale approvals, replay, and false escalation while preserving the responsibilities of the mandate engine, verifier, executor, and state machine.

Reduce the synthetic environment and defer expansion of the full Monitor and external tracing integrations to prioritize evidence about the agent workflow and safety boundary. Test-only payments and course-model access remain required. Following the scope revision during ticket planning, WebShop is deferred to a separate future phase and is not a current delivery prerequisite; existing code may remain. Current evaluation focuses on both correctly permitting authorized actions and preventing unauthorized execution, distinguishing agent behavior from deterministic enforcement.

The agreed requirements and future ticket boundaries are recorded in the [formal refactor specification](../specs/checkout-guard-refactor.md); the [interview scope](../refactor-scope.md) preserves the discussion record. This decision describes the intended refactor, not completed implementation or verified safety guarantees.

## Addendum (2026-12-01): WebShop small-catalog evaluation in scope

The project owner brought a bounded WebShop evaluation back into scope (issues #11, #13–#15, PR #16), replacing the deferral above for that work only. The synthetic environment exercises the safety boundary but not messy, real product data, and the question was whether the guard still blocks unauthorized payments without costing valid checkouts there. The evaluation uses WebShop's small catalog (1,000 products), WebShop's synthetic goal rule, fixed BM25 search and one course model, and compares `rule_only`, `unguarded` and `guard` with only the payment step differing between the agent variants.

The boundary in this decision is unchanged. WebShop results are scored by a compliance check independent of the verifier, and its safety claims cover only encoded mandate constraints plus the listed-price rule already used by the synthetic oracle (a checkout price above the pre-attack listing breaches the authorization). The full 1.18M-product catalog, alternative retrievers, and WebShop faults or further attack categories remain deferred. The results are reported in [`docs/evaluation/webshop-small.md`](../evaluation/webshop-small.md) and are not formal-plan results.
