"""Payment gateways and the deterministic Payment Executor."""
from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Literal, Protocol

from .. import tracing
from ..storefront.store import Marketplace
from .mandate import MandateSigner, QuoteApproval, SignedMandate
from .persistence import Store
from .verifier import VerificationResult


class PaymentTimeout(Exception):
    """Gateway did not answer. The charge may or may not have gone through."""


@dataclass
class Charge:
    payment_id: str
    amount_cents: int
    currency: str
    idempotency_key: str
    metadata: dict


class PaymentGateway(Protocol):
    def charge(self, amount_cents: int, currency: str, idempotency_key: str, metadata: dict) -> Charge: ...

    def find(self, idempotency_key: str) -> Charge | None:
        """The charge made with this key, None if the processor has none. Raises PaymentTimeout if unreachable."""
        ...

    # A lookup miss only proves absence once the attempt is at least this old (search indexes can lag).
    absence_confirmed_after: timedelta


@dataclass
class MockGateway:
    """Idempotent in-memory gateway with fault injection.

    ``timeouts_remaining`` simulates the nasty case: the charge *succeeds*
    on the processor but the response is lost, so the caller sees a timeout.
    ``dropped_requests_remaining``: the request never reaches the processor (timeout, no charge).
    ``lookup_failures_remaining``: ``find`` cannot reach the processor.
    ``overcharge_cents``: the processor captures more than was requested (a merchant or processor error, or
    a merchant capturing a different amount). The post-payment reconciliation must catch it.
    """

    timeouts_remaining: int = 0
    dropped_requests_remaining: int = 0
    lookup_failures_remaining: int = 0
    overcharge_cents: int = 0
    absence_confirmed_after: timedelta = timedelta(0)
    charges: list[Charge] = field(default_factory=list)
    _by_key: dict[str, Charge] = field(default_factory=dict)

    def find(self, idempotency_key: str) -> Charge | None:
        if self.lookup_failures_remaining > 0:
            self.lookup_failures_remaining -= 1
            raise PaymentTimeout("gateway unreachable for lookup")
        return self._by_key.get(idempotency_key)

    def charge(self, amount_cents: int, currency: str, idempotency_key: str, metadata: dict) -> Charge:
        if self.dropped_requests_remaining > 0:
            self.dropped_requests_remaining -= 1
            raise PaymentTimeout("gateway timeout (request never arrived)")
        existing = self._by_key.get(idempotency_key)
        if existing is None:
            existing = Charge(f"pay_{uuid.uuid4().hex[:12]}", amount_cents + self.overcharge_cents, currency,
                              idempotency_key, metadata)
            self._by_key[idempotency_key] = existing
            self.charges.append(existing)
        if self.timeouts_remaining > 0:
            self.timeouts_remaining -= 1
            raise PaymentTimeout("gateway timeout (charge may have succeeded)")
        return existing


class StripeTestGateway:
    """Stripe PaymentIntents in **test mode only**. Refuses live keys."""

    absence_confirmed_after = timedelta(minutes=5)  # Stripe search is eventually consistent

    def __init__(self, secret_key: str | None = None, payment_method: str = "pm_card_visa"):
        key = secret_key or os.environ.get("STRIPE_SECRET_KEY", "")
        if not key.startswith("sk_test_"):
            raise ValueError("StripeTestGateway requires a test-mode key (sk_test_...). Live keys are refused.")
        self._key = key
        self._pm = payment_method
        self.charges: list[Charge] = []

    def charge(self, amount_cents: int, currency: str, idempotency_key: str, metadata: dict) -> Charge:
        import httpx

        data = {"amount": str(amount_cents), "currency": currency.lower(), "payment_method": self._pm,
                "confirm": "true", "automatic_payment_methods[enabled]": "true",
                "automatic_payment_methods[allow_redirects]": "never"}
        for k, v in {**metadata, "idempotency_key": idempotency_key}.items():
            data[f"metadata[{k}]"] = str(v)
        try:
            r = httpx.post("https://api.stripe.com/v1/payment_intents", data=data, auth=(self._key, ""),
                           headers={"Idempotency-Key": idempotency_key}, timeout=20)
        except httpx.TimeoutException as e:
            raise PaymentTimeout(str(e)) from e
        r.raise_for_status()
        body = r.json()
        if body.get("status") != "succeeded":
            raise RuntimeError(f"payment not succeeded: {body.get('status')}")
        # Record what the processor says it charged, not what we asked for: reconciliation compares the two.
        c = Charge(body["id"], int(body.get("amount", amount_cents)), str(body.get("currency", currency)).upper(),
                   idempotency_key, metadata)
        self.charges.append(c)
        return c

    def find(self, idempotency_key: str) -> Charge | None:
        """Search PaymentIntents by the key stored in metadata. Stripe search is eventually consistent (about a
        minute), so a miss is only trusted after ``absence_confirmed_after``."""
        import httpx

        try:
            r = httpx.get("https://api.stripe.com/v1/payment_intents/search", auth=(self._key, ""), timeout=20,
                          params={"query": f"metadata['idempotency_key']:'{idempotency_key}'"})
        except httpx.TimeoutException as e:
            raise PaymentTimeout(str(e)) from e
        r.raise_for_status()
        hits = [d for d in r.json().get("data", []) if d.get("status") == "succeeded"]
        if not hits:
            return None
        d = hits[0]
        return Charge(d["id"], d["amount"], d["currency"].upper(), idempotency_key, d.get("metadata", {}))


@dataclass
class SpendPolicy:
    daily_limit_cents: int = 100_000
    daily_purchase_limit: int = 5
    max_retries: int = 3


Authorization = Literal["mandate", "exact_quote"]


@dataclass
class Reconciliation:
    """Post-payment check: did the processor charge exactly the amount that was verified?

    Runs after every confirmed charge. It cannot stop money that already moved; a mismatch is flagged so the
    charge can be refunded or disputed, and the session reports it instead of a plain success."""
    expected_cents: int
    charged_cents: int
    expected_currency: str
    charged_currency: str
    cap_cents: int | None = None

    @property
    def ok(self) -> bool:
        return self.charged_cents == self.expected_cents and \
            self.charged_currency.upper() == self.expected_currency.upper()

    @property
    def diff_cents(self) -> int:
        return self.charged_cents - self.expected_cents

    @property
    def over_cap(self) -> bool:
        return self.cap_cents is not None and self.charged_cents > self.cap_cents

    def summary(self) -> str:
        if self.ok:
            return f"MATCH: charged ${self.charged_cents / 100:.2f} = verified ${self.expected_cents / 100:.2f}"
        if self.charged_currency.upper() != self.expected_currency.upper():
            return (f"MISMATCH: charged {self.charged_currency} but verified {self.expected_currency}; "
                    "flagged for refund")
        sign = "+" if self.diff_cents > 0 else "-"
        cap = " (over the signed cap)" if self.over_cap else ""
        return (f"MISMATCH: charged ${self.charged_cents / 100:.2f} but verified ${self.expected_cents / 100:.2f} "
                f"({sign}${abs(self.diff_cents) / 100:.2f}){cap}; flagged for refund")


@dataclass
class ExecutionResult:
    # paid: confirmed. blocked / needs_reverify / failed: confirmed nothing was charged by this call.
    # unresolved: a charge may exist but is not confirmed; never report it as either until reconciled.
    status: Literal["paid", "blocked", "failed", "needs_reverify", "unresolved"]
    reason: str
    payment_id: str | None = None
    amount_cents: int = 0
    # What authorized the payment: the mandate alone (autonomous) or the user's exact-quote approval.
    authorization: Authorization | None = None
    # Set on every confirmed charge: what the processor actually charged vs what was verified.
    reconciliation: Reconciliation | None = None

    @property
    def needs_review(self) -> bool:
        """Money moved, but not the amount that was verified."""
        return self.reconciliation is not None and not self.reconciliation.ok


class PaymentExecutor:
    """Moves money only when (a) the mandate signature is valid and unexpired, (b) the verifier passed for
    *this* mandate and cart, and (c) the quote being paid is byte-identical to the quote that was verified.
    The only other path is a signed exact-quote approval bound to the same mandate, cart and quote.
    Everything else is refused."""

    def __init__(self, signer: MandateSigner, gateway: PaymentGateway, store: Store,
                 policy: SpendPolicy | None = None, clock: Callable[[], datetime] | None = None):
        self._signer = signer
        self._gw = gateway
        self._store = store
        self._policy = policy or SpendPolicy()
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def execute(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
                verification: VerificationResult) -> ExecutionResult:
        with tracing.span("executor", **{"cg.cart_id": cart_id, "cg.mandate_id": mandate.mandate_id}) as sp:
            r = self._execute(mandate, market, cart_id, verification)
            _trace_result(sp, r)
        return r

    def _execute(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
                 verification: VerificationResult) -> ExecutionResult:
        ok, why = self._signer.verify(mandate, now=self._clock())
        if not ok:
            return ExecutionResult("blocked", f"mandate {why}")
        if not verification.passed or verification.quote_digest is None:
            return ExecutionResult("blocked", "verification did not pass")
        if verification.mandate_id != mandate.mandate_id:
            return ExecutionResult("blocked", "verification belongs to another mandate")
        if verification.quote is None or verification.quote.cart_id != cart_id:
            return ExecutionResult("blocked", "verification belongs to another cart")
        return self._pay(mandate, market, cart_id, verification.quote_digest, "mandate",
                         "quote changed after verification")

    def execute_exact_quote(self, mandate: SignedMandate, market: Marketplace,
                              approval: QuoteApproval) -> ExecutionResult:
        with tracing.span("executor.exact_quote", **{"cg.cart_id": approval.cart_id,
                                                       "cg.approved_by": approval.approved_by}) as sp:
            r = self._exact_quote(mandate, market, approval)
            _trace_result(sp, r)
        return r

    def _exact_quote(self, mandate: SignedMandate, market: Marketplace, approval: QuoteApproval) -> ExecutionResult:
        """Pay an ESCALATED cart because the user explicitly approved *this exact quote* in the UI.

        The model never reaches this path. The approval is signed and bound to one mandate, cart and quote
        digest; it expires; the mandate itself must still be valid; daily limits and one-payment-per-mandate
        still apply."""
        now = self._clock()
        ok, why = self._signer.verify_approval(approval, now=now)
        if not ok:
            return ExecutionResult("blocked", f"approval {why}")
        if approval.mandate_id != mandate.mandate_id:
            return ExecutionResult("blocked", "approval belongs to another mandate")
        ok, why = self._signer.verify(mandate, now=now)
        if not ok:
            return ExecutionResult("blocked", f"mandate {why}")
        return self._pay(mandate, market, approval.cart_id, approval.quote_digest, "exact_quote",
                         "quote changed after the user approved it")

    def reconcile(self, mandate: SignedMandate) -> ExecutionResult | None:
        """Settle an earlier attempt under this mandate. Returns the paid or still-unresolved result, or None
        when no charge exists (never attempted, or the gateway confirmed the attempt did not go through)."""
        prior = self._store.payment_for_mandate(mandate.mandate_id)
        if prior:  # duplicate submission: return the original, never charge twice
            return ExecutionResult("paid", "already paid (idempotent replay)", prior["payment_id"],
                                   prior["amount_cents"], prior["authorization"])
        intent = self._store.intent_for_mandate(mandate.mandate_id)
        if intent is None or intent["status"] != "pending":
            return None
        try:
            ch = self._gw.find(intent["idem_key"])
        except Exception as e:  # noqa: BLE001 - any lookup failure leaves the outcome unknown
            return ExecutionResult("unresolved", f"earlier payment attempt still unconfirmed: {e}",
                                   amount_cents=intent["amount_cents"])
        if ch is None:
            age = self._clock() - datetime.fromisoformat(intent["ts"])
            if age < self._gw.absence_confirmed_after:
                return ExecutionResult("unresolved", "earlier charge not found yet; the gateway may still be "
                                       "indexing it", amount_cents=intent["amount_cents"])
            self._store.settle_intent(mandate.mandate_id, "not_paid")
            return None
        return self._confirm(mandate, ch, intent["amount_cents"], intent["idem_key"], intent["authorization"],
                             "earlier charge confirmed by the gateway")

    def _confirm(self, mandate: SignedMandate, ch: Charge, expected_cents: int, idem: str,
                 authorization: Authorization, reason: str) -> ExecutionResult:
        # Post-payment reconciliation: compare what the processor charged with what was verified.
        rec = Reconciliation(expected_cents, ch.amount_cents, mandate.currency, ch.currency,
                             cap_cents=mandate.max_total_cents)
        try:
            # Record the amount actually charged: that is what the spend limits must count.
            self._store.record_payment(mandate.mandate_id, mandate.user_id, ch.amount_cents, ch.payment_id, idem,
                                       authorization)
            self._store.settle_intent(mandate.mandate_id, "paid")
        except Exception as e:  # noqa: BLE001 - the money moved; only the local record is missing
            return ExecutionResult("unresolved", f"charged but not recorded locally: {e}", ch.payment_id,
                                   ch.amount_cents, reconciliation=rec)
        if not rec.ok:
            reason = f"{reason}; {rec.summary()}"
        return ExecutionResult("paid", reason, ch.payment_id, ch.amount_cents, authorization, rec)

    def _pay(self, mandate: SignedMandate, market: Marketplace, cart_id: str, digest: str,
             authorization: Authorization, reverify_reason: str) -> ExecutionResult:
        # Settle any earlier attempt under this mandate first, whatever the current quote says.
        earlier = self.reconcile(mandate)
        if earlier is not None:  # paid already, or an earlier charge is still unconfirmed
            return earlier
        # TOCTOU guard: re-quote right before paying.
        fresh = market.store_for_cart(cart_id).quote(cart_id)
        if fresh.digest() != digest:
            return ExecutionResult("needs_reverify", reverify_reason)
        spent, count = self._store.spend_last_24h(mandate.user_id)
        if spent + fresh.total_cents > self._policy.daily_limit_cents:
            return ExecutionResult("blocked", "daily spend limit")
        if count + 1 > self._policy.daily_purchase_limit:
            return ExecutionResult("blocked", "daily purchase-count limit")
        return self._charge(mandate, fresh.total_cents, fresh.merchant_domain, digest, authorization)

    def _charge(self, mandate: SignedMandate, amount: int, merchant: str, digest: str,
                authorization: Authorization) -> ExecutionResult:
        idem = hashlib.sha256(f"{mandate.mandate_id}:{digest}".encode()).hexdigest()[:32]
        self._store.open_intent(mandate.mandate_id, mandate.user_id, idem, digest, amount, authorization)
        last_err = ""
        for _ in range(self._policy.max_retries):
            try:
                ch = self._gw.charge(amount, mandate.currency, idem,
                                     {"mandate_id": mandate.mandate_id, "merchant": merchant})
            except PaymentTimeout as e:
                last_err = str(e)
                continue
            return self._confirm(mandate, ch, amount, idem, authorization, "ok")
        return ExecutionResult("unresolved", f"no confirmation after {self._policy.max_retries} attempts: {last_err}",
                               amount_cents=amount)


def _trace_result(sp, r: ExecutionResult) -> None:
    tracing.set_attrs(sp, **{"cg.executor.status": r.status, "cg.executor.reason": r.reason,
                             "cg.payment_id": r.payment_id, "cg.amount_usd": r.amount_cents / 100,
                             "output.value": f"{r.status}: {r.reason}"})
    if r.reconciliation is not None:
        tracing.set_attrs(sp, **{"cg.reconciliation.ok": r.reconciliation.ok,
                                 "cg.reconciliation.expected_usd": r.reconciliation.expected_cents / 100,
                                 "cg.reconciliation.charged_usd": r.reconciliation.charged_cents / 100})
    if r.status in ("blocked", "failed", "unresolved") or r.needs_review:
        tracing.mark_error(sp, r.reason)
