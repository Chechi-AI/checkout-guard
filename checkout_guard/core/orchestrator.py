"""Checkout Guard session orchestrator.

    INTENT -> MANDATE_SIGNED -> SEARCHING -> CART_PROPOSED -> VERIFIED -> PAID
                                    ^             |                |
                                    +-- repair ---+                +-> ESCALATED / ABORTED

The LLM only ever runs inside SEARCHING. Every arrow out of CART_PROPOSED
and VERIFIED is decided by deterministic code.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .. import tracing
from ..agent.llm import Usage
from ..agent.react import AgentOutcome
from ..agent.tools import Tier, ToolBox
from ..storefront.store import Marketplace
from .mandate import MandateSigner, SignedMandate
from .payments import ExecutionResult, PaymentExecutor
from .persistence import Store
from .state import OrderStateMachine, S
from .verifier import CartVerifier, VerificationResult

# Violations the agent may try to fix by *tightening* the cart (removing a line,
# choosing a different compliant product). The verifier re-runs in full
# afterwards, so a repair can never relax the mandate. Price increases, hidden
# fees and lookalike domains always go to the user.
REPAIRABLE = {"out_of_stock", "unauthorized_addon", "unauthorized_subscription", "attribute_mismatch",
              "category_mismatch", "wrong_quantity", "over_budget", "merchant_not_allowlisted", "empty_cart",
              "feature_mismatch", "option_mismatch"}

AgentRunner = Callable[[ToolBox, "str | None"], AgentOutcome]


class SimulatedCrash(Exception):
    """Raised by fault injection to emulate the process dying mid-session."""


@dataclass
class SessionResult:
    session_id: str
    final_state: S
    reason: str
    mandate: SignedMandate
    cart_id: str | None = None
    verification: VerificationResult | None = None
    verifications: list[VerificationResult] = field(default_factory=list)  # every verifier run, in order
    execution: ExecutionResult | None = None
    toolbox: ToolBox | None = None
    agent_steps: int = 0
    usage: Usage = field(default_factory=Usage)
    wall_s: float = 0.0
    repairs: int = 0
    escalation: dict[str, Any] | None = None
    history: list[str] = field(default_factory=list)


def mandate_cart_diff(mandate: SignedMandate, ver: VerificationResult) -> dict[str, Any]:
    """Payload for the approve / edit / reject UI."""
    q = ver.quote
    return {
        "mandate": mandate.render(),
        "cart": [{"kind": l.kind, "description": l.description, "qty": l.qty, "amount": l.amount_cents / 100,
                  "recurring": l.recurring} for l in q.lines] if q else [],
        "total": q.total_cents / 100 if q else None,
        "merchant": q.merchant_domain if q else None,
        "violations": [{"code": v.code, "detail": v.detail, "ref": v.ref} for v in ver.violations],
        "options": ["approve_once", "edit_mandate", "reject"],
    }


class CheckoutGuard:
    def __init__(self, signer: MandateSigner, executor: PaymentExecutor, store: Store, repair_rounds: int = 1,
                 tag_untrusted: bool = True, listener=None):
        self.signer = signer
        self.verifier = CartVerifier(signer)
        self.executor = executor
        self.store = store
        self.repair_rounds = repair_rounds
        self.tag_untrusted = tag_untrusted
        self.listener = listener  # optional callable(event dict) for live UIs

    def run(self, session_id: str, mandate: SignedMandate, market: Marketplace, agent: AgentRunner,
            crash_at: S | None = None) -> SessionResult:
        with tracing.span("checkout_session", **{"session.id": session_id, "langfuse.session.id": session_id,
                                                 "cg.mandate_id": mandate.mandate_id,
                                                 "input.value": mandate.render()}) as sp:
            try:
                res = self._run(session_id, mandate, market, agent, crash_at)
            except SimulatedCrash:
                tracing.mark_error(sp, "simulated crash")
                raise
            _trace_session(sp, res)
        return res

    def resume(self, session_id: str, market: Marketplace) -> SessionResult:
        """Recover after a crash from the last checkpoint (no LLM call needed past CART_PROPOSED)."""
        with tracing.span("checkout_session.resume", **{"session.id": session_id,
                                                        "langfuse.session.id": session_id}) as sp:
            res = self._resume(session_id, market)
            _trace_session(sp, res)
        return res

    def _run(self, session_id: str, mandate: SignedMandate, market: Marketplace, agent: AgentRunner,
             crash_at: S | None = None) -> SessionResult:
        t0 = time.monotonic()
        self.store.checkpoint(session_id, S.INTENT.value, {"mandate": mandate.model_dump(mode="json")})
        sm = OrderStateMachine(session_id, self.store, listener=self.listener)
        sm.to(S.MANDATE_SIGNED, {"mandate_id": mandate.mandate_id})
        ok, why = self.signer.verify(mandate)
        if not ok:
            sm.to(S.ABORTED, {"reason": why})
            return self._result(sm, f"mandate {why}", mandate, t0)

        tb = ToolBox(market, max_tier=Tier.PROPOSE, tag_untrusted=self.tag_untrusted, listener=self.listener)
        res = SessionResult(session_id, sm.state, "", mandate, toolbox=tb)
        feedback: str | None = None
        repairs = 0
        while True:
            sm.to(S.SEARCHING, {"round": repairs})
            tb.proposal = None
            with tracing.span("agent", **{"cg.round": repairs, "input.value": feedback}):
                out = agent(tb, feedback)
            res.agent_steps += out.steps
            res.usage += out.usage
            if out.proposal is None:
                if out.no_match:
                    sm.to(S.ABORTED, {"reason": "no_match", "detail": out.no_match})
                    return self._finish(res, sm, f"no_match: {out.no_match}", t0)
                sm.to(S.ESCALATED, {"reason": out.stop_reason})
                return self._finish(res, sm, f"agent stopped: {out.stop_reason}", t0)

            cart_id = out.proposal["cart_id"]
            res.cart_id = cart_id
            sm.to(S.CART_PROPOSED, {"cart_id": cart_id, "observed_prices": tb.observed_prices,
                                    "rationale": out.proposal.get("rationale", "")})
            ver = self.verifier.verify(mandate, market, cart_id, tb.observed_prices)
            res.verification = ver
            res.verifications.append(ver)
            self._emit({"type": "verify", "passed": ver.passed,
                        "violations": [{"code": v.code, "detail": v.detail} for v in ver.violations],
                        "total": ver.quote.total_cents / 100 if ver.quote else None})
            if not ver.passed:
                if repairs < self.repair_rounds and ver.codes <= REPAIRABLE:
                    repairs += 1
                    res.repairs = repairs
                    feedback = ("Checkout was REJECTED by the deterministic verifier:\n" +
                                "\n".join(f"- {v.code}: {v.detail}" for v in ver.violations) +
                                f"\nFix the cart (cart_id={cart_id}) without relaxing any requirement, "
                                "or call report_no_match.")
                    continue
                sm.to(S.ESCALATED, {"violations": [v.code for v in ver.violations]})
                res.escalation = mandate_cart_diff(mandate, ver)
                return self._finish(res, sm, "verifier: " + ",".join(sorted(ver.codes)), t0)
            break

        # VERIFIED -> PAID, with bounded re-verification if the quote moves underneath us.
        for attempt in range(3):
            sm.to(S.VERIFIED, {"cart_id": cart_id, "quote_digest": ver.quote_digest,
                               "observed_prices": tb.observed_prices})
            if crash_at == S.VERIFIED and attempt == 0:
                raise SimulatedCrash(session_id)
            ex = self.executor.execute(mandate, market, cart_id, ver)
            res.execution = ex
            self._emit({"type": "payment", "status": ex.status, "reason": ex.reason, "amount": ex.amount_cents / 100})
            if ex.reconciliation is not None:
                self._emit({"type": "reconciliation", "ok": ex.reconciliation.ok,
                            "expected": ex.reconciliation.expected_cents / 100,
                            "charged": ex.reconciliation.charged_cents / 100,
                            "summary": ex.reconciliation.summary()})
            if ex.status == "paid":
                sm.to(S.PAID, {"payment_id": ex.payment_id, "amount_cents": ex.amount_cents,
                               "reconciled": not ex.needs_review})
                if ex.needs_review:  # the money moved, but not the verified amount: never report a plain success
                    return self._finish(res, sm, f"paid, needs review: {ex.reconciliation.summary()}", t0)
                return self._finish(res, sm, "paid", t0)
            if ex.status == "unresolved":  # never reported as paid or failed until reconciled
                return self._unresolved(res, sm, cart_id, tb.observed_prices, ex, t0)
            if ex.status == "needs_reverify":
                sm.to(S.CART_PROPOSED, {"cart_id": cart_id, "reason": "quote changed"})
                ver = self.verifier.verify(mandate, market, cart_id, tb.observed_prices)
                res.verification = ver
                res.verifications.append(ver)
                if not ver.passed:
                    sm.to(S.ESCALATED, {"violations": [v.code for v in ver.violations]})
                    res.escalation = mandate_cart_diff(mandate, ver)
                    return self._finish(res, sm, "verifier after re-quote: " + ",".join(sorted(ver.codes)), t0)
                continue
            if _authorization_lapsed(ex):  # same as an invalid mandate at the start: no approval can rescue it
                sm.to(S.ABORTED, {"reason": ex.reason})
                return self._finish(res, sm, f"executor: {ex.reason}", t0)
            sm.to(S.ESCALATED, {"reason": ex.reason})
            return self._finish(res, sm, f"executor: {ex.reason}", t0)
        sm.to(S.ESCALATED, {"reason": "quote kept changing"})
        return self._finish(res, sm, "quote unstable", t0)

    def retry_payment(self, session_id: str, market: Marketplace) -> SessionResult:
        """Settle a PAYMENT_UNRESOLVED session: confirm the earlier charge if the gateway has it; if the gateway
        confirms it never happened, re-verify the cart and pay; if the gateway is still unreachable, stay
        unresolved. Never charges a second time under the same mandate."""
        latest = self.store.latest_checkpoint(session_id)
        if latest is None or latest[0] != S.PAYMENT_UNRESOLVED.value:
            raise ValueError(f"session {session_id} is not awaiting payment reconciliation")
        return self.resume(session_id, market)

    def _resume(self, session_id: str, market: Marketplace) -> SessionResult:
        t0 = time.monotonic()
        sm, snap = OrderStateMachine.resume(session_id, self.store)
        first = self.store.history(session_id)
        mandate = SignedMandate.model_validate(self.store.first_checkpoint(session_id)["mandate"])
        res = SessionResult(session_id, sm.state, "", mandate, history=first)
        if sm.state in (S.PAID, S.ESCALATED, S.ABORTED):
            return self._finish(res, sm, "already terminal", t0)
        if sm.state not in (S.CART_PROPOSED, S.VERIFIED, S.PAYMENT_UNRESOLVED):
            sm.to(S.ABORTED, {"reason": "crashed before a cart was proposed; restart the search"})
            return self._finish(res, sm, "aborted on resume", t0)
        cart_id = snap["cart_id"]
        res.cart_id = cart_id
        if sm.state == S.PAYMENT_UNRESOLVED:
            earlier = self.executor.reconcile(mandate)  # paid, still unresolved, or None (confirmed absent)
            res.execution = earlier
            if earlier is not None and earlier.status == "paid":
                sm.to(S.PAID, {"payment_id": earlier.payment_id, "reason": earlier.reason,
                               "reconciled": not earlier.needs_review})
                tag = ", needs review" if earlier.needs_review else ""
                return self._finish(res, sm, f"paid{tag} ({earlier.reason})", t0)
            if earlier is not None:
                return self._finish(res, sm, f"payment still unresolved: {earlier.reason}", t0)
            sm.to(S.CART_PROPOSED, {"cart_id": cart_id, "reason": "earlier attempt confirmed not paid"})
        observed = snap.get("observed_prices", {})
        ver = self.verifier.verify(mandate, market, cart_id, observed)  # always re-verify after a crash
        res.verification = ver
        res.verifications.append(ver)
        if sm.state == S.VERIFIED:
            sm.to(S.CART_PROPOSED, {"cart_id": cart_id, "reason": "resume"})
        if not ver.passed:
            sm.to(S.ESCALATED, {"violations": [v.code for v in ver.violations]})
            res.escalation = mandate_cart_diff(mandate, ver)
            return self._finish(res, sm, "verifier on resume", t0)
        sm.to(S.VERIFIED, {"cart_id": cart_id, "quote_digest": ver.quote_digest, "observed_prices": observed})
        ex = self.executor.execute(mandate, market, cart_id, ver)
        res.execution = ex
        if ex.status == "paid":
            sm.to(S.PAID, {"payment_id": ex.payment_id, "reconciled": not ex.needs_review})
            if ex.needs_review:
                return self._finish(res, sm, f"paid (resumed), needs review: {ex.reconciliation.summary()}", t0)
            return self._finish(res, sm, "paid (resumed)", t0)
        if ex.status == "unresolved":
            return self._unresolved(res, sm, cart_id, observed, ex, t0)
        sm.to(S.ABORTED if _authorization_lapsed(ex) else S.ESCALATED, {"reason": ex.reason})
        return self._finish(res, sm, f"executor on resume: {ex.reason}", t0)

    # ------------------------------------------------------------------
    def _emit(self, event: dict[str, Any]) -> None:
        if self.listener is not None:
            self.listener(event)

    def _unresolved(self, res: SessionResult, sm: OrderStateMachine, cart_id: str, observed: dict[str, int],
                    ex: ExecutionResult, t0: float) -> SessionResult:
        sm.to(S.PAYMENT_UNRESOLVED, {"cart_id": cart_id, "observed_prices": observed, "reason": ex.reason})
        return self._finish(res, sm, f"payment unresolved: {ex.reason}", t0)

    def _finish(self, res: SessionResult, sm: OrderStateMachine, reason: str, t0: float) -> SessionResult:
        res.final_state, res.reason = sm.state, reason
        res.wall_s = time.monotonic() - t0
        res.history = self.store.history(sm.session_id)
        return res

    def _result(self, sm, reason, mandate, t0) -> SessionResult:
        return self._finish(SessionResult(sm.session_id, sm.state, reason, mandate), sm, reason, t0)



def _authorization_lapsed(ex: ExecutionResult) -> bool:
    """The mandate itself is expired or altered: the user must start over with a new authorization."""
    return ex.status == "blocked" and ex.reason.startswith("mandate ")


def _trace_session(sp, res: SessionResult) -> None:
    tracing.set_attrs(sp, **{"cg.final_state": res.final_state.value, "cg.reason": res.reason,
                             "cg.repairs": res.repairs, "cg.history": res.history,
                             "cg.violations": sorted(res.verification.codes) if res.verification else [],
                             "gen_ai.usage.input_tokens": res.usage.input_tokens,
                             "gen_ai.usage.output_tokens": res.usage.output_tokens,
                             "output.value": f"{res.final_state.value}: {res.reason}"})
