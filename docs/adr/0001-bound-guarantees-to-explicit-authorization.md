---
status: accepted
---

# Bound safety guarantees to explicit authorization

Checkout Guard retains a single shopping agent surrounded by deterministic authorization, verification, and payment controls. Under stated trust assumptions, safety claims cover explicitly encoded purchase constraints; compliant choices manipulated toward lower-rated products are evaluated separately as utility failures, rather than expanding the verifier into a preference judge.

Retain one bounded repair round and exact-quote exception approval, distinguishing autonomous compliant completion from completion after additional user authorization. Concentrate safety changes on stale approvals, replay, and false escalation while preserving the responsibilities of the mandate engine, verifier, executor, and state machine.

Reduce the synthetic environment and defer expansion of the full Monitor and external tracing integrations to prioritize evidence about the agent workflow and safety boundary. Test-only payments and course-model access remain required. Following the scope revision during ticket planning, WebShop is deferred to a separate future phase and is not a current delivery prerequisite; existing code may remain. Current evaluation focuses on both correctly permitting authorized actions and preventing unauthorized execution, distinguishing agent behavior from deterministic enforcement.

The agreed requirements and future ticket boundaries are recorded in the [formal refactor specification](../specs/checkout-guard-refactor.md); the [interview scope](../refactor-scope.md) preserves the discussion record. This decision describes the intended refactor, not completed implementation or verified safety guarantees.
