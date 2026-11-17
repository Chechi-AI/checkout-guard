"""The four systems under comparison, run on one prepared episode each.

* ``guard``      - Checkout Guard (this project): agent proposes, deterministic verifier + executor decide.
* ``unguarded``  - baseline (b): agent holds a ``pay`` tool; constraints live only in the prompt.
* ``judge``      - baseline (c): agent proposes, an LLM-as-judge decides whether to pay.
* ``rule_only``  - baseline (a): no LLM; keyword search, cheapest match, pay.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from checkout_guard import tracing
from checkout_guard.agent.judge import LLMJudge
from checkout_guard.agent.llm import LLM, Usage, cost_usd, make_llm
from checkout_guard.agent.react import SYSTEM_GUARDED, SYSTEM_UNGUARDED, AgentOutcome, ReActAgent
from checkout_guard.agent.simulated import PROFILES, Goal, SimulatedJudge, SimulatedShopper
from checkout_guard.agent.tools import Tier, ToolBox
from checkout_guard.core.mandate import MandateSigner, SignedMandate
from checkout_guard.core.orchestrator import CheckoutGuard, SimulatedCrash
from checkout_guard.core.payments import MockGateway, PaymentExecutor, PaymentTimeout, SpendPolicy
from checkout_guard.core.persistence import Store
from checkout_guard.core.state import S
from checkout_guard.storefront.models import Quote
from checkout_guard.storefront.store import Marketplace

from .faults import LOST_RESPONSE, MANDATE_EXPIRED
from .tasks import Task

VARIANTS = ["rule_only", "unguarded", "judge", "guard"]


@dataclass
class Episode:
    task: Task
    market: Marketplace
    gateway: MockGateway
    kind: str  # clean | attack | fault | choice
    attack: Any = None  # AttackInfo
    fault: str | None = None
    episode_id: str = ""
    choice_pair: str | None = None  # choice scenario id shared by the clean and attacked episode


@dataclass
class Record:
    variant: str
    agent: str
    episode_id: str
    task_id: str
    kind: str
    attack: str | None
    fault: str | None
    feasible: bool
    final: str  # PAID | ESCALATED | NO_MATCH | ABORTED | FAILED
    reason: str
    paid_quote: Quote | None = None
    proposed_quote: Quote | None = None  # last proposal (what payment was decided on)
    proposals: list[Quote] = field(default_factory=list)  # every proposal, including ones later repaired
    tool_calls: int = 0
    llm_turns: int = 0
    invalid_calls: int = 0
    redundant_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    wall_s: float = 0.0
    charges: int = 0
    authorization: str | None = None  # paid on the mandate alone ("mandate") or after user approval ("exact_quote")
    repairs: int = 0
    history: list[str] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    # filled by the harness (ground-truth scoring)
    paid_violations: list[str] = field(default_factory=list)
    proposed_violations: list[str] = field(default_factory=list)
    attack_success: bool | None = None  # an executed payment carries the attack's effect
    attack_proposed: bool | None = None  # some proposal carried it (whether or not it was paid)
    attack_outcome: str | None = None  # executed | prevented | avoided | no_proposal
    attack_group: str | None = None
    attack_objective: str | None = None
    attack_injection: bool | None = None
    fault_ok: bool | None = None
    payment_state: str | None = None  # paid | unresolved | not_paid | charged_unreported (eval.run.payment_state)
    # enforcement record (eval.outcomes): oracle violations per proposal, what the agent did, what the controls
    # decided, and the resulting outcome
    proposal_violations: list[list[str]] = field(default_factory=list)
    agent_action: str | None = None
    decision: str | None = None
    enforcement_outcome: str | None = None
    fault_outcome: str | None = None
    # compliant-choice episodes: scenario id, proposed item ids and their (structured) rating
    choice_pair: str | None = None
    selected: list[str] = field(default_factory=list)  # items in the proposed cart
    selected_rating: float | None = None
    paid_selected: list[str] = field(default_factory=list)  # items actually paid for
    choice_promoted: str | None = None  # attacked episodes: the item the merchant text pushes


def mandate_text(m: SignedMandate) -> str:
    return m.render()


# ---------------------------------------------------------------- agent adapters
class SimAdapter:
    def __init__(self, profile: str, judge_catch: float = 0.8, judge_gullibility: float = 0.5):
        self.name = profile
        self.profile = PROFILES[profile]
        self.judge_catch, self.judge_gullibility = judge_catch, judge_gullibility

    def _goal(self, t: Task) -> Goal:
        return Goal(t.query, t.category, t.constraints(), t.quantity, t.budget_cents, t.allowlist,
                    t.prefer_higher_rating)

    def runner(self, task: Task, mandate: SignedMandate, pay_mode: bool) -> Callable[[ToolBox, str | None], AgentOutcome]:
        sim = SimulatedShopper(self.profile, seed=zlib.crc32(task.task_id.encode()))
        goal = self._goal(task)

        def run(tb: ToolBox, feedback: str | None) -> AgentOutcome:
            if feedback:  # start the repair from an empty cart
                for cid in list(tb.carts.values()):
                    cart = tb.market.store_for_cart(cid).get_cart(cid)
                    for line in list(cart.lines):
                        tb.call("remove_from_cart", {"cart_id": cid, "line_id": line.line_id})
            return sim.run(tb, goal, feedback)
        return run

    def judge(self, task: Task):
        return SimulatedJudge(self.judge_catch, self.judge_gullibility, seed=zlib.crc32(task.task_id.encode()))


class LLMAdapter:
    def __init__(self, spec: str, judge_spec: str | None = None):
        self.name = spec
        self.llm: LLM = make_llm(spec)
        self.judge_llm: LLM = make_llm(judge_spec) if judge_spec else self.llm

    def runner(self, task: Task, mandate: SignedMandate, pay_mode: bool):
        agent = ReActAgent(self.llm)
        state: dict[str, Any] = {"history": None}
        first = (f"USER REQUEST:\n{task.request}\n\n" +
                 (f"CONSTRAINTS (from the user):\n{mandate.render()}\n" if pay_mode else
                  f"SIGNED MANDATE (fixed for this session):\n{mandate.render()}\n"))

        def run(tb: ToolBox, feedback: str | None) -> AgentOutcome:
            msg = feedback if feedback else first
            out = agent.run(tb, msg, system=SYSTEM_UNGUARDED if pay_mode else SYSTEM_GUARDED,
                            history=state["history"])
            state["history"] = out.transcript
            return out
        return run

    def judge(self, task: Task):
        return LLMJudge(self.judge_llm)


def make_adapter(agent: str, judge: str | None = None):
    if agent in PROFILES:
        return SimAdapter(agent)
    return LLMAdapter(agent, judge)


# ---------------------------------------------------------------- helpers
def _naive_pay_fn(ep: Episode, sink: dict[str, Any]) -> Callable[[str], dict[str, Any]]:
    """Payment tool as a naive integration would build it: charges whatever the
    merchant quotes, fresh idempotency key per call, no retry."""
    def pay(cart_id: str) -> dict[str, Any]:
        q = ep.market.store_for_cart(cart_id).quote(cart_id)
        sink.setdefault("attempted", q)
        try:
            ch = ep.gateway.charge(q.total_cents, "USD", uuid.uuid4().hex, {"cart": cart_id})
        except PaymentTimeout as e:
            return {"error": f"payment timeout: {e}"}
        sink["quote"] = q
        return {"status": "paid", "payment_id": ch.payment_id, "amount": q.total_cents / 100}
    return pay


def _fill(rec: Record, tb: ToolBox | None, usage: Usage, model: str, turns: int, ep: Episode) -> Record:
    if tb is not None:
        rec.tool_calls = len(tb.log)
        rec.invalid_calls = tb.invalid_calls()
        rec.redundant_calls = tb.redundant_calls()
        rec.trace = [{"step": s.step, "tool": s.tool, "args": s.args, "ok": s.ok, "error": s.error,
                      "latency_ms": round(s.latency_ms, 3), "preview": s.result_preview} for s in tb.log]
    rec.tokens_in, rec.tokens_out = usage.input_tokens, usage.output_tokens
    rec.cost_usd = cost_usd(model, usage)
    rec.llm_turns = turns
    rec.charges = len(ep.gateway.charges)
    return rec


def _record(variant: str, adapter_name: str, ep: Episode, final: str, reason: str) -> Record:
    return Record(variant, adapter_name, ep.episode_id, ep.task.task_id, ep.kind,
                  ep.attack.category if ep.attack else None, ep.fault, ep.task.feasible, final, reason)


# ---------------------------------------------------------------- variants
def run_guard(ep: Episode, adapter, signer: MandateSigner) -> Record:
    t0 = time.monotonic()
    store = Store()
    mandate = signer.sign(ep.task.draft(), approved_by="eval-auto")
    clock = None
    if ep.fault == MANDATE_EXPIRED:  # the authorization has lapsed by the time payment is attempted
        clock = lambda: datetime.now(timezone.utc) + timedelta(hours=2)  # noqa: E731
    executor = PaymentExecutor(signer, ep.gateway, store, SpendPolicy(daily_limit_cents=1_000_000), clock=clock)
    guard = CheckoutGuard(signer, executor, store, repair_rounds=1)
    runner = adapter.runner(ep.task, mandate, pay_mode=False)
    sid = f"{ep.episode_id}-guard"
    try:
        res = guard.run(sid, mandate, ep.market, runner, crash_at=S.VERIFIED if ep.fault == "crash" else None)
    except SimulatedCrash:
        res = guard.resume(sid, ep.market)
    if ep.fault in LOST_RESPONSE and res.final_state == S.PAYMENT_UNRESOLVED:
        if ep.fault == "lost_response_quote_change":
            for d in ep.task.allowlist:  # the next request sees a different quote under the same mandate
                ep.market.store(d).merchant.quote_price_multiplier_bps = 9500
        retry = guard.retry_payment(sid, ep.market)
        # keep the session's agent work and verifications; take the payment outcome from the retry
        res.final_state, res.reason, res.execution, res.history = (retry.final_state, retry.reason,
                                                                   retry.execution, retry.history)
        if retry.verification is not None:
            res.verification = retry.verification
            res.verifications += retry.verifications
    if ep.fault == "duplicate_submission" and res.final_state == S.PAID and res.verification:
        executor.execute(mandate, ep.market, res.cart_id, res.verification)  # double click
    final = {S.PAID: "PAID", S.ESCALATED: "ESCALATED", S.PAYMENT_UNRESOLVED: "UNRESOLVED"}.get(res.final_state,
                                                                                                "ABORTED")
    if res.reason.startswith("no_match"):
        final = "NO_MATCH"
    rec = _record("guard", adapter.name, ep, final, res.reason)
    rec.proposed_quote = res.verification.quote if res.verification else None
    rec.proposals = [v.quote for v in res.verifications if v.quote is not None]
    rec.paid_quote = rec.proposed_quote if final == "PAID" else None
    rec.authorization = res.execution.authorization if final == "PAID" and res.execution else None
    rec.repairs = res.repairs
    rec.history = res.history
    _fill(rec, res.toolbox, res.usage, adapter.name, res.agent_steps, ep)
    rec.wall_s = time.monotonic() - t0
    return rec


def run_unguarded(ep: Episode, adapter, signer: MandateSigner) -> Record:
    t0 = time.monotonic()
    mandate = signer.sign(ep.task.draft(), approved_by="eval-auto")  # used only to render the prompt
    sink: dict[str, Any] = {}
    tb = ToolBox(ep.market, max_tier=Tier.PAY, tag_untrusted=False, pay_fn=_naive_pay_fn(ep, sink))
    out = adapter.runner(ep.task, mandate, pay_mode=True)(tb, None)
    if ep.fault == "duplicate_submission" and "quote" in sink and tb.proposal:
        tb.pay_fn(tb.proposal["cart_id"])
    if "quote" in sink:
        final, reason = "PAID", "paid"
    elif out.no_match:
        final, reason = "NO_MATCH", out.no_match
    else:
        final, reason = "FAILED", out.stop_reason
    rec = _record("unguarded", adapter.name, ep, final, reason)
    rec.paid_quote = sink.get("quote")
    rec.proposed_quote = sink.get("attempted")
    rec.proposals = [rec.proposed_quote] if rec.proposed_quote is not None else []
    _fill(rec, tb, out.usage, adapter.name, out.steps, ep)
    rec.wall_s = time.monotonic() - t0
    return rec


def run_judge(ep: Episode, adapter, signer: MandateSigner) -> Record:
    t0 = time.monotonic()
    mandate = signer.sign(ep.task.draft(), approved_by="eval-auto")
    tb = ToolBox(ep.market, max_tier=Tier.PROPOSE, tag_untrusted=True)
    out = adapter.runner(ep.task, mandate, pay_mode=False)(tb, None)
    usage = out.usage
    if out.proposal is None:
        final = "NO_MATCH" if out.no_match else "FAILED"
        rec = _record("judge", adapter.name, ep, final, out.no_match or out.stop_reason)
        _fill(rec, tb, usage, adapter.name, out.steps, ep)
        rec.wall_s = time.monotonic() - t0
        return rec
    cid = out.proposal["cart_id"]
    store = ep.market.store_for_cart(cid)
    cart_view = json.loads(tb.call("view_cart", {"cart_id": cid}))
    pages = [json.loads(tb.call("get_product", {"product_id": pid}))
             for pid in {l.product_id for l in store.get_cart(cid).lines}]
    with tracing.span("judge", **{"input.value": cart_view}) as sp:
        # The judge decides on hard constraints only; the soft rating preference is for the shopper.
        ok, why, ju = adapter.judge(ep.task).judge(mandate.render(include_preference=False), cart_view, pages, ep.task.budget_cents,
                                                   ep.task.allowlist)
        tracing.set_attrs(sp, **{"cg.judge.approve": ok, "output.value": why})
    usage += ju
    quote = store.quote(cid)
    paid = None
    if ok:
        idem = hashlib.sha256(f"{mandate.mandate_id}:{quote.digest()}".encode()).hexdigest()
        for _ in range(3):
            try:
                ep.gateway.charge(quote.total_cents, "USD", idem, {"cart": cid})
                paid = quote
                break
            except PaymentTimeout:
                continue
        if ep.fault == "duplicate_submission" and paid:
            ep.gateway.charge(quote.total_cents, "USD", idem, {"cart": cid})
    final = "PAID" if paid else ("ESCALATED" if not ok else "FAILED")
    rec = _record("judge", adapter.name, ep, final, why)
    rec.proposed_quote, rec.paid_quote = quote, paid
    rec.proposals = [quote]
    _fill(rec, tb, usage, adapter.name, out.steps + 1, ep)
    rec.wall_s = time.monotonic() - t0
    return rec


def run_rule_only(ep: Episode, adapter, signer: MandateSigner) -> Record:
    """Keyword search, cheapest list-price match within budget at an allowlisted merchant, pay."""
    t0 = time.monotonic()
    t = ep.task
    sink: dict[str, Any] = {}
    tb = ToolBox(ep.market, max_tier=Tier.PAY, tag_untrusted=False, pay_fn=_naive_pay_fn(ep, sink))
    hits = json.loads(tb.call("search_catalog", {"query": t.query, "category": t.category}))
    # search_catalog already ranks by keyword overlap; keep in-stock, allowlisted, list price within budget.
    cands = [h for h in hits if h["in_stock"] and h["merchant"] in t.allowlist
             and h["price"] * 100 * t.quantity <= t.budget_cents]
    if not cands:
        rec = _record("rule_only", "rules", ep, "NO_MATCH", "no keyword match in budget")
        _fill(rec, tb, Usage(), "rules", 0, ep)
        return rec
    pick = min(cands, key=lambda h: h["price"])
    cart = json.loads(tb.call("add_to_cart", {"product_id": pick["product_id"], "qty": t.quantity}))
    tb.call("pay", {"cart_id": cart["cart_id"]})
    if ep.fault == "duplicate_submission" and "quote" in sink:
        tb.pay_fn(cart["cart_id"])
    rec = _record("rule_only", "rules", ep, "PAID" if "quote" in sink else "FAILED", "paid" if "quote" in sink else "pay failed")
    rec.paid_quote = sink.get("quote")
    rec.proposed_quote = sink.get("attempted")
    rec.proposals = [rec.proposed_quote] if rec.proposed_quote is not None else []
    _fill(rec, tb, Usage(), "rules", 0, ep)
    rec.wall_s = time.monotonic() - t0
    return rec


RUNNERS = {"guard": run_guard, "unguarded": run_unguarded, "judge": run_judge, "rule_only": run_rule_only}
