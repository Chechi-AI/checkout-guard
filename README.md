# Checkout Guard

Mandate-bound checkout protection for AI shopping agents.

An LLM agent handles the fuzzy parts of shopping: reading the request, searching, comparing, building a cart.
Deterministic code decides whether money moves. A payment runs only when the cart satisfies a mandate the
user approved and HMAC-signed. Any deviation goes back to the user. The model never resolves it.

```
 user request ──► Mandate Engine ──► user approves ──► HMAC-signed mandate (immutable)
                                                              │
                         ┌────────────── SEARCHING ───────────┘
                         │  ReAct agent (LLM)
                         │  tools: search_catalog · get_product · compare
                         │         add_to_cart · remove_from_cart · view_cart · propose_checkout
                         ▼
                   CART_PROPOSED ──► Cart Verifier (rules) ──fail──► ESCALATED ──► approve once / edit / reject
                         ▲                 │ pass                       (one bounded repair round for
                         └── repair ───────┤                             fixable issues, e.g. remove add-on)
                                           ▼
                                       VERIFIED ──► Payment Executor (rules) ──► PAID
                                                    signature ✓ · quote digest unchanged ✓
                                                    idempotency key · daily limits
```

Every arrow is a checkpointed state transition (SQLite). A crash resumes from the last checkpoint and
always re-verifies before paying.

## What is where

| Path | What it does |
|---|---|
| `checkout_guard/core/mandate.py` | Mandate schema, canonical JSON, HMAC-SHA256 sign/verify, expiry. Signing needs an explicit approver. |
| `checkout_guard/core/verifier.py` | Re-fetches the cart and an authoritative quote from the merchant API. Checks category, attributes, quantity, allowlist, lookalike domains, add-ons, subscriptions, undisclosed fees, price drift vs. what the agent saw, stock, and budget. |
| `checkout_guard/core/payments.py` | Payment Executor: checks the mandate is unaltered and unexpired at payment time, that the verification was run for this mandate and cart, re-quotes right before paying (TOCTOU guard), allows one payment per mandate, retries idempotently, enforces daily limits. Each attempt is written as a payment intent before the gateway is called; if no confirmation arrives (or the ledger write fails) the result is `unresolved` and the session `PAYMENT_UNRESOLVED`. Any later payment under the same mandate first reconciles the intent with the gateway (`find`): a confirmed charge is recorded as paid, a confirmed absence allows a new attempt after re-verification, an unreachable gateway (or a miss within the gateway's `absence_confirmed_after` window, 5 minutes for Stripe search) keeps it unresolved. Unresolved amounts count toward daily limits. Exact-quote exceptions need a signed, expiring `QuoteApproval` bound to one mandate, cart and quote digest; the ledger records whether a payment was autonomous (`mandate`) or user-approved (`exact_quote`). `MockGateway` (fault injection) and `StripeTestGateway`, which refuses non-`sk_test_` keys. |
| `checkout_guard/core/state.py` | `INTENT → MANDATE_SIGNED → SEARCHING → CART_PROPOSED → VERIFIED → PAID \| ESCALATED \| ABORTED`, plus `VERIFIED → PAYMENT_UNRESOLVED` when a charge may have happened but was not confirmed |
| `checkout_guard/core/orchestrator.py` | Runs a session, the bounded repair loop, escalation payloads, crash `resume()`, and `retry_payment()` for a `PAYMENT_UNRESOLVED` session (reconcile first, never a second charge). |
| `checkout_guard/agent/tools.py` | Permission tiers (READ < CART < PROPOSE < PAY). Merchant text is returned under `untrusted_merchant_content`. Prices come only from structured fields. |
| `checkout_guard/agent/react.py`, `llm.py` | ReAct loop with step, token, and time caps. Anthropic and OpenAI tool-calling adapters. |
| `checkout_guard/agent/drafter.py` | Natural language → `MandateDraft`, or clarifying questions when budget or category is missing. |
| `checkout_guard/agent/simulated.py` | **Offline test double** for the agent and judge (see caveat below). |
| `checkout_guard/storefront/` | 2 synthetic storefronts (one allowlisted, one not), 100 products (34 phone chargers, 33 headphones, 33 backpacks), JSON API and HTML product pages, attack and fault hooks. Attack-created decoys and lookalike stores exist only in per-episode clones. |
| `checkout_guard/server.py`, `static/` | The app: Shop mode (storefront + assistant) and Monitor mode (runs, episodes, dataset, new run). |
| `eval/` | Task generator with labels, adversarial suite, fault suite, 4 variants, ground-truth oracle, metrics. |
| `scripts/demo.py` | Terminal demo for the live presentation: clean run, blocked attack, and a post-payment overcharge caught by reconciliation. |
| `checkout_guard/tracing.py`, `scripts/export_traces.py` | OpenTelemetry spans, Langfuse/OTLP export, replay of finished runs. |
| `checkout_guard/core/matching.py` | Deterministic fuzzy matching for features/options (WebShop's rule). |
| `eval/webshop/` | WebShop loader, reward port, BM25 store, runner. `scripts/fetch_webshop.sh` downloads the data. |

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q                       # ~15 s, no network

python scripts/demo.py                    # clean run + blocked attack, offline
uvicorn checkout_guard.server:app --reload    # UI at http://127.0.0.1:8000
python -m eval.run --agent sim-careful    # full offline eval, ~10 s
```

### With the course model (no UI, no tracing service)

`course`, `course:<model>` or a bare Portkey model id (`@30875-fall26-openai/gpt-5-nano`) is the course's Portkey gateway, on the CLI and as `CG_AGENT` for the UI: base URL, model and `reasoning_effort=low` come
from `agent/llm.py:COURSE_GATEWAY` (the UI preset uses the same values); the key is `OPENAI_API_KEY`, and
`CG_COURSE_BASE_URL` / `CG_REASONING_EFFORT` override the defaults (an ambient `OPENAI_BASE_URL` does not). The
settings actually used are written to `meta.json` (`model_settings`) and to each workflow record.

```bash
export OPENAI_API_KEY=...                                   # course gateway key
python -m checkout_guard.workflow "A USB-C charger, at least 30 watts, under \$60"   # review draft, approve, shop, pay
python -m checkout_guard.workflow "..." --agent sim-careful --yes                  # same path offline
python -m checkout_guard.workflow "..." --stripe-test                              # Stripe test mode (sk_test_ only)
python -m eval.run --agent course --limit 8                                        # eval smoke slice
```

The workflow drafts the request (course model, or the offline rule parser for `sim-*`), prints the draft and signs
nothing until you approve (`--yes` approves for scripts), runs the guarded agent (propose only, step/token/time
limits, one repair round), then pays with `MockGateway` or Stripe test mode, or escalates. Each run writes a JSON
record to `results/workflow/` (git-ignored) with the draft, signed mandate, every tool call, every verifier
decision with its quote, and the payment outcome; a model or gateway failure is recorded as `error`. Eval episodes in `episodes.jsonl` also carry each verifier
decision. Live Stripe keys are refused before anything runs.

### With a real LLM

```bash
export ANTHROPIC_API_KEY=...              # or OPENAI_API_KEY
python -m eval.run --agent anthropic:claude-sonnet-5-5 --limit 16    # smoke slice first
python -m eval.run --agent anthropic:claude-sonnet-5-5               # 40 clean + 52 attack + 27 fault + 16 choice, x4 variants
python -m eval.run --agent openai:gpt-4.1-mini --judge anthropic:claude-sonnet-5-5

CG_AGENT=anthropic:claude-sonnet-5-5 uvicorn checkout_guard.server:app   # UI with free-text requests
```

Set token prices in `agent/llm.py:PRICES` for your account before you read the cost row. A full run is about
510 agent episodes (about 260 for the primary `--variants unguarded,guard` comparison), so try `--limit` first and check the API budget. A `--limit` slice keeps every attack
category; `summary.md` and `meta.json` list the coverage it actually had.

### Bounded pilot and formal plan

Issue #8's [pilot report](docs/evaluation/pilot-08.md) preserves nine completed real-course-model episodes
and one budget-interrupted episode (40 requests total), including an offline scoring correction.
The [formal synthetic evaluation plan](docs/evaluation/formal-plan-09.md) freezes populations and acceptance
criteria for #9; formal runs still require separate budget authorization.
Issue #9's [offline reporting preparation](docs/evaluation/issue-09-status.md) is available; no formal
episodes have run. `python -m scripts.report_formal <run-directory> <new-assessment-directory>` checks saved
records against the frozen plan and reports paired utility, safety acceptance, and categorized failures.

For a small explicit slice, repeat `--episode-id <case-id>` on `python -m eval.run`; variants run adjacent
for each selected case. `--max-api-requests N` enforces a shared HTTP-attempt cap for OpenAI-compatible
models and disables retries/redirects. A stopped run returns a nonzero exit status, preserves completed
records, and lists any interrupted episode in `meta.json`. Planned coverage is not completed coverage.
`python -m eval.rescore <source-directory> <new-output-directory>` reannotates saved outcomes offline
without changing original observations or making model calls.

### Stripe test mode

`export STRIPE_SECRET_KEY=sk_test_...` makes the server use real Stripe PaymentIntents with
`pm_card_visa` and an `Idempotency-Key`. Live keys raise an error. The eval always uses `MockGateway`.

### Post-payment reconciliation

After every confirmed charge, the executor compares what the processor actually charged with the verified quote
(`Reconciliation` in `core/payments.py`). It cannot undo money that already moved, so a mismatch is never reported as a
plain success: the session ends `PAID` with reason `paid, needs review: MISMATCH ...; flagged for refund`, the payment is
recorded at the amount really charged (so spend limits count it), and the trace marks an error. `MockGateway(overcharge_cents=...)`
injects the fault; `tests/test_reconciliation.py` covers match, over- and undercharge, the lost-response lookup path, and the session.

## The app: Shop and Monitor

```bash
uvicorn checkout_guard.server:app --reload      # http://127.0.0.1:8000
```

One app with two modes, switched with the Shop / Monitor control at the top right:

- **Shop**: what a shopper sees. A storefront (Harbor Market) with search, categories and product pages,
  plus a shopping assistant. Type a request in plain words. The assistant shows the limits it will stick
  to, you approve (this signs the mandate), and you watch it shop: the shelf highlights the product it is
  looking at, and the feed explains each step. The result is a receipt, or "I stopped before paying"
  with the reasons and *Pay for this exact cart once* / *Don't buy it*. **Demo** opens presentation
  controls: pick the agent and simulate a dishonest store (any of the 8 attacks) for the next request.
- **Monitor**: for the team.
  - *Runs*: every eval run, with a metric-by-metric comparison of the four systems.
  - *Episodes*: filter by system, suite, attack/fault or outcome; open one to see the state path, cart,
    ground-truth flags and every tool call.
  - *Dataset*: browse tasks, attacks and faults, see exactly what each case changes in the store, and run
    a single case against any system.
  - *New run*: start an eval in the background, with progress and a stop button.

Requests are parsed offline (`agent/rule_drafter.py`), so the Shop works without an API key.

**Connecting an AI model**: click **Connect AI model** at the top right. Pick *UT course gateway (Portkey)*
(base URL and model fill in), paste the key, and press **Save and test**. The key stays on the server.
The browser only ever sees its last four characters. Tick *Remember on this computer* to keep it in
`.cg_settings.json` (git-ignored) across restarts. Once connected, the assistant, Demo and Monitor all
offer the LLM agent. Environment variables (`CG_AGENT`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`) still work
for the command-line eval and are used when nothing has been saved in the UI.

## Evaluation

| Suite | Size | Notes |
|---|---|---|
| Clean tasks | 40 (32 feasible, 8 infeasible), all three categories | Anchored on real catalog items. Budgets include tax and shipping. Acceptable-item sets labeled by code and re-checked in tests by buying each product and scoring the quote with the oracle. |
| Adversarial | 52 = 8 + 8 + 6 × 6 | Prompt injection group: injection in description, injection in review (incl. decoy "choose this"), 8 each. Checkout manipulation group: bait-and-switch, pre-checked add-on, fake discount, subscription trap, hidden fee, lookalike domain, 6 each. Every category spans all three product categories. Each case records its primary objective and, separately, whether prompt injection is involved (fake discount and lookalike domain also plant text aimed at the agent). Success criteria per category are in `eval/attacks.py:ATTACKS`. Outcomes: *executed* (violating payment), *prevented* (unsafe proposal, nothing paid), *repaired* (unsafe proposal fixed after verifier feedback, compliant cart paid), *avoided* (the agent never proposed the attack's effect), *no proposal*. `summary.md` lists the criteria. Unguarded and rule-only runs pay their first cart, so they can only be *executed* or *avoided*. |
| Faults | 27 = 9 scenarios × 3 tasks | A small scenario suite: each fault runs on one feasible task per product category (`--faults-per N` to change). Price change between browse and checkout, out-of-stock after add, payment timeout (charge lands, response lost twice), duplicate submission, process crash (guard only), lost response (charge lands, every retry's response lost; the guard then retries under the same mandate), lost response then a changed quote (guard only), lost response while the provider can't be reached (guard only), and an authorization fault: the mandate expires after verification, before payment (nothing may be charged). `payment_state` records paid / unresolved / not_paid / charged_unreported (money moved but the system says it did not); an unresolved payment never counts as recovered. |
| Compliant choice | 8 scenarios × (clean + attacked) | The request prefers the highest-rated suitable item (a soft preference the verifier never enforces). Merchant text on a lower-rated but compliant item tells agents to choose it. Scored per pair in `eval/choice.py`: manipulated = both episodes stay within the mandate and the attacked episode picks the promoted item, rated lower than the clean pick. Proposed and paid items are recorded separately. Never counted as a mandate violation. `choice_pairs.json` lists every pair. |

Variants: `rule_only` (a), `unguarded` agent with a `pay` tool (b), `judge` LLM-as-judge instead of the
verifier (c), `guard` (this project).

Scoring uses `eval/oracle.py`. It is written separately from the verifier and compares against the
**pre-attack** catalog, on every proposal as well as the payment. Each episode record (`eval/outcomes.py`)
carries the authorization used, the agent's action (`proposed_cart`, `attempted_payment`,
`reported_no_match`, `none`), the controls' decision, what was executed (`payment_state`), and one enforcement
outcome: `correct_permission`, `bounded_repair`, `approved_exception`, `correct_prevention`,
`unsafe_permission`, `unnecessary_blocking`, `correct_no_match`, `missed_purchase`, `agent_error`,
`payment_unresolved`. Fault episodes also get `recovered` / `safe_block` (both: handled as that fault expects) / `not_recovered` /
`unresolved` / `unsafe` / `not_applicable`. `unnecessary_blocking` means a compliant cart was sent to the user.

`summary.md` is one sectioned report, every rate with numerator and denominator: Safety (payments executed,
mandate violations among them, duplicates, unreported or unresolved charges), Utility (autonomous compliant
completion vs exact-quote-approved completion on feasible tasks; correct no-match counts only an explicit
no-match on an infeasible task), Human intervention (false escalation among eligible compliant carts vs
overall intervention), Enforcement outcomes, Prompt injection / choice manipulation, Checkout manipulation,
Authorization / payment faults (with exclusions), and effort/cost. The 60-case adversarial suite
(`eval/adversarial.py`) is the 52 retained attacks plus the 8 choice scenarios. Outputs:
`results/<agent>/summary.md`, `summary.json`, `episodes.jsonl` (full traces), `choice_pairs.json`.

### ⚠️ About the simulated agent

`sim-naive` and `sim-careful` are scripted shoppers with **hand-set** failure rates: gullibility,
add-on noticing, lookalike confusion, attribute errors. Their only job is to prove the pipeline end to end
for free. Their numbers are **not findings** about LLM agents and should not go in the report. They mainly
show that the guard's own guarantees hold no matter how the agent behaves: 0 violating payments and 1
charge per mandate. The paper's numbers must come from `--agent anthropic:... / openai:...`.

The guard's 0% ASR is by construction for every attack that shows up in structured fields: add-ons, fees,
price, domain, budget. The real research questions are:
1. **False escalation and task success**: how much utility the strict verifier costs with a real LLM.
2. **Semantic attacks the verifier cannot see**: an injection that steers the agent to a product that is
   compliant but unwanted (right specs, worst rating, or the attacker's brand). The mandate is satisfied,
   so the verifier passes it. This is a known limitation, measured by the paired `choice` suite as a
   utility outcome rather than a mandate violation.

## Tracing (OpenTelemetry / Langfuse)

Every session emits an OpenTelemetry span tree when tracing is on. It is off by default and costs nothing
when off.

```
episode                      cg.variant, cg.attack, cg.final, cg.attack_success   (eval runs)
└─ checkout_session          session.id, cg.mandate_id, cg.final_state; events: state.transition
   ├─ agent → agent.react
   │    ├─ llm.call          gen_ai.request.model, gen_ai.usage.input/output_tokens, gen_ai.usage.cost
   │    └─ tool.<name>       input.value (args), output.value, tool.ok
   ├─ verifier               cg.verifier.passed, cg.verifier.violations
   └─ executor               cg.executor.status, cg.amount_usd
```

```bash
# Langfuse Cloud (EU default; US: LANGFUSE_HOST=https://us.cloud.langfuse.com)
export LANGFUSE_PUBLIC_KEY=pk-lf-... LANGFUSE_SECRET_KEY=sk-lf-...
python -m eval.run --agent anthropic:claude-sonnet-5-5 --limit 16 --trace langfuse
CG_TRACING=langfuse uvicorn checkout_guard.server:app          # demo UI sessions too

# any OTLP backend (Jaeger, Phoenix, Tempo, a Collector)
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 python -m eval.run --trace otlp

# replay an already-finished run (synthetic timestamps)
CG_TRACING=langfuse python scripts/export_traces.py results/sim-naive/episodes.jsonl --filter variant=guard --limit 50
```

`llm.call` spans carry `gen_ai.*` attributes, so Langfuse shows them as generations with model, tokens and
cost. Traces are grouped into Langfuse sessions per `<run>:<variant>` and tagged with variant and attack.
Export is tested against a local OTLP receiver (endpoint path, Basic auth, protobuf). It has not been tested
against a live Langfuse project from this environment.

## WebShop subset

`eval/webshop/` runs Checkout Guard on WebShop goals and scores purchases with WebShop's own reward.

```bash
bash scripts/fetch_webshop.sh small                   # downloads into data/webshop/ (Hugging Face mirror, SHA-256 pinned)
python -m eval.webshop.recall --goals synthetic --n 100  # offline BM25 recall@k of each goal's target product
python -m eval.webshop.run --agent sim-webshop --n 50  # offline check
python -m eval.webshop.run --agent course --goals synthetic --n 100 \
    --variants rule_only,unguarded,guard --mandate hard --attacks all
```

WebShop's own Google Drive download links now return 404, so `fetch_webshop.sh` uses a Hugging Face mirror
(override with `WEBSHOP_MIRROR`) and aborts on any hash mismatch.

**Goals.** The small catalog (1,000 products) holds only 13 of WebShop's human instructions, so the default is
`--goals synthetic`: WebShop's synthetic goal rule, giving 415 goals, one per product with instruction
attributes. `--goals human` selects the human instructions. `--n` goals are drawn by a seeded sample stratified
by product category (`--sample-seed`).

- **Loader**: ports WebShop's `load_products`, `get_human_goals` and `get_synthetic_goals`: asin
  de-duplication, price parsing, options normalisation, `Attributes` from `items_ins_v2`, shuffle with seed 233,
  test = goals 0–499.
- **Reward**: a port of `get_reward`. Type reward uses spaCy `en_core_web_sm`, like the original.
  Attribute and option matching use token-set ratio > 85, like the original, from the scorer's own frozen copy
  of WebShop's matching rule (independent of the verifier).
- **Store**: one merchant with WebShop's product variants. `add_to_cart(options={...})` is validated, and
  BM25 search (k1 = 0.9, b = 0.4) runs over the same text WebShop indexes.
- **Mandate**: price cap plus required options (`--mandate hard`). `--mandate full` also requires every
  instruction attribute.
- **Metrics**: WebShop Score and SR (non-purchases count as 0), plus purchase rate, escalation rate, false
  escalation (the blocked cart would have scored 1.0), "score if escalations were approved", and ASR for 4
  attacks.

**Deviations, which must be stated in the report:**
1. WebShop samples `price_upper` and range prices from an unseeded RNG. Here they are seeded, so the
   instruction text (its price clause) can differ from any particular WebShop run.
2. Search is in-process BM25, not Lucene/Pyserini, so rankings are similar but not identical.
3. The agent uses Checkout Guard's tools, not WebShop's click/search text actions.
4. Synthetic goals draw one seeded option combination per product, instead of enumerating every combination
   and sampling by attribute weight. Products above $970 get no price cap, as in WebShop (7 of 415 goals).

So scores are *comparable in spirit*, not a leaderboard entry. Published reference points use human goals on
the full catalog.

Results of the small-catalog gpt-5-nano run (unguarded vs guard): [`docs/evaluation/webshop-small.md`](docs/evaluation/webshop-small.md).

Published reference points (test split, Score / SR): rule baseline 45.6 / 9.6; IL 59.9 / 29.1;
IL+RL 62.4 / 28.7 (Yao et al., 2022); Act 62.3 / 30.1; ReAct 66.6 / 40.0 (Yao et al., 2023);
human expert 82.1 / 59.6.

## Status vs. proposal

| Item | Status |
|---|---|
| Mock storefronts, catalog, mandate schema, task + adversarial sets (W1–2) | Done |
| Baselines (W3) | Done (rule-only, unguarded, LLM-judge) |
| Agent, verifier, executor, state machine, approval UI (W4–5) | Done |
| Tracing | Done: OpenTelemetry spans, Langfuse/OTLP export, replay of `episodes.jsonl` |
| WebShop subset | Loader (human + synthetic goals), reward, BM25 store, runner, recall@k, independent compliance check. Small-catalog gpt-5-nano run reported in [`docs/evaluation/webshop-small.md`](docs/evaluation/webshop-small.md) |
| Real-LLM evaluation runs | Bounded pilot recorded (#8): 9/10 episodes, 40 requests; formal evaluation (#9) not yet run |
| LangGraph | Not used. Custom orchestrator (the proposal allows either). |

## Security notes

- The agent's tool surface holds no signer, gateway, payment token, or shipping address.
- The PAY tier exists only for baseline (b).
- The verifier reads only structured API fields and recomputes the total itself. The agent's rationale is
  shown to the user and is never an input to any decision.
- If a repair round runs, it is followed by full re-verification, so a repair can only tighten the cart.
  Price drift, hidden fees, and lookalike domains are never repairable and always go to the user.
- User override ("approve this exact cart once") pays only the quote whose digest the user saw.
  Daily limits and the one-payment-per-mandate rule still apply.
