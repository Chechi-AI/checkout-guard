# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
pip install -r requirements.txt            # Python >= 3.11
python -m pytest -q                        # full suite, offline, a few seconds
python -m pytest tests/test_verifier.py -q                 # one file
python -m pytest tests/test_mandate.py::test_name -q       # one test
python -m pytest -k "replay or idempotent" -q              # by keyword

python scripts/demo.py                     # terminal demo: clean run + blocked attack, offline
uvicorn checkout_guard.server:app --reload # Shop + Monitor UI at http://127.0.0.1:8000
python -m eval.run --agent sim-careful     # full offline eval (~10 s), writes results/<agent>/
python -m eval.run --agent anthropic:<model> --limit 16    # LLM smoke slice; always use --limit first
```

`eval.run` flags: `--agent` (`sim-naive | sim-careful | anthropic:<model> | openai:<model>`), `--judge`, `--variants`, `--suites clean,attack,fault`, `--tasks`, `--limit`, `--out`, `--trace off|console|otlp|langfuse`.

No linter or formatter is configured.

## Architecture

Core idea: an LLM agent does the fuzzy shopping work, but **deterministic code alone decides whether money moves**. A payment runs only if the cart satisfies an HMAC-signed mandate the user approved; any deviation escalates to the user, never back to the model for self-approval.

Flow (`core/state.py`): `INTENT → MANDATE_SIGNED → SEARCHING → CART_PROPOSED → VERIFIED → PAID | ESCALATED | ABORTED`.

- `core/mandate.py`: mandate schema, canonical JSON, HMAC sign/verify, expiry. Signing requires an explicit approver; a draft is not an authorization.
- `agent/drafter.py` / `agent/rule_drafter.py`: natural language to `MandateDraft` (LLM or offline rules). The UI uses the rule drafter so it works without an API key.
- `agent/react.py` + `agent/tools.py`: single ReAct loop. Tools are gated by permission tiers `READ < CART < PROPOSE < PAY`. The guarded agent can only `propose_checkout`; only the `unguarded` baseline gets a `pay` tool.
- `core/verifier.py`: re-fetches cart and an authoritative quote from the merchant (does not trust what the agent reports) and checks every mandate constraint plus add-ons, subscriptions, fees, lookalike domains, price drift, stock, budget (incl. tax/shipping).
- `core/payments.py`: executor re-quotes right before paying (TOCTOU guard), binds to quote digest, one payment per mandate, idempotency keys, daily limits. `MockGateway` (fault injection, used by all evals/tests) and `StripeTestGateway` (refuses non-`sk_test_` keys).
- `core/orchestrator.py`: drives a session, at most one bounded repair round (always followed by full re-verification), escalation payloads, exact-quote approval, and crash `resume()` from SQLite checkpoints (`core/persistence.py`). Resume always re-verifies before paying.
- `storefront/`: synthetic in-process `Marketplace` (merchants, catalog, carts, quotes) with attack and fault hooks. Tests take `build_marketplace().clone()` per test (see `tests/conftest.py` fixtures `market`, `signer`, `store`, `gateway`, `executor`, `verifier`, helper `pick`).
- `agent/simulated.py`: scripted `sim-*` shoppers/judge with hand-set failure rates. Pipeline test doubles only; their numbers are not research findings.
- `agent/llm.py`: Anthropic/OpenAI adapters and `PRICES` table used for cost metrics. `settings.py`: model settings saved from the UI (`.cg_settings.json`, git-ignored) or env (`CG_AGENT`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `ANTHROPIC_API_KEY`).
- `server.py` + `static/`: FastAPI app, Shop mode (storefront + assistant) and Monitor mode (runs, episodes, dataset, background eval).
- `tracing.py`: OpenTelemetry spans, off by default; `CG_TRACING` selects exporter.

### Evaluation (`eval/`)

Four variants: `rule_only`, `unguarded` (agent has `pay`), `judge` (LLM-as-judge instead of verifier), `guard` (this system). Suites: clean tasks (`data/tasks.jsonl`), adversarial attacks (`attacks.py`), faults (`faults.py`). Scoring is done by `eval/oracle.py`, which is intentionally independent of the verifier and compares against the **pre-attack** catalog; do not make the oracle reuse verifier logic. Outputs `results/<agent>/summary.{md,json}` and `episodes.jsonl` (git-ignored).

`eval/webshop/` (WebShop port) is deferred; don't extend it in the current phase.

## Refactor in progress

The repo is mid-refactor. Authoritative requirements: `docs/specs/checkout-guard-refactor.md`; decision record: `docs/adr/0001-bound-guarantees-to-explicit-authorization.md`; discussion record: `docs/refactor-scope.md`. Key constraints:

- Safety claims cover only explicitly encoded mandate constraints. Compliant-choice manipulation (e.g. steering to a lower-rated but compliant product) is a utility failure measured separately; do not turn the verifier into a preference/rating judge.
- Keep the single agent, at most one repair round, and exact-quote approval (applies to that one quote only, never reusable permission).
- Planned reduced environment: 2 storefronts, 100 products (34 phone chargers, 33 headphones, 33 backpacks), 40 tasks (32 feasible / 8 infeasible), 60 attacks. Tasks and attacks reference generated product IDs, so regenerate labels when the catalog changes.
- Safety work focuses on stale approval, replay/unknown payment outcomes, and false escalation. Monitor UI and tracing stay but are not expanded.
- Domain terms (purchase mandate, mandate violation, false escalation, autonomous compliant completion, exact-quote approval) are defined in `GLOSSARY.md` (local, git-ignored); use them precisely.

Repository documents are written in English.
