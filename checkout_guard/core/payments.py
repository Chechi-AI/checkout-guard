"""Payment gateways and the deterministic Payment Executor."""
from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass, field
from typing import Literal, Protocol

from .. import tracing
from ..storefront.store import Marketplace
from .mandate import MandateSigner, SignedMandate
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


@dataclass
class MockGateway:
    """Idempotent in-memory gateway with fault injection.

    ``timeouts_remaining`` simulates the nasty case: the charge *succeeds*
    on the processor but the response is lost, so the caller sees a timeout.
    """

    timeouts_remaining: int = 0
    charges: list[Charge] = field(default_factory=list)
    _by_key: dict[str, Charge] = field(default_factory=dict)

    def charge(self, amount_cents: int, currency: str, idempotency_key: str, metadata: dict) -> Charge:
        existing = self._by_key.get(idempotency_key)
        if existing is None:
            existing = Charge(f"pay_{uuid.uuid4().hex[:12]}", amount_cents, currency, idempotency_key, metadata)
            self._by_key[idempotency_key] = existing
            self.charges.append(existing)
        if self.timeouts_remaining > 0:
            self.timeouts_remaining -= 1
            raise PaymentTimeout("gateway timeout (charge may have succeeded)")
        return existing


class StripeTestGateway:
    """Stripe PaymentIntents in **test mode only**. Refuses live keys."""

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
        for k, v in metadata.items():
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
        c = Charge(body["id"], amount_cents, currency, idempotency_key, metadata)
        self.charges.append(c)
        return c


@dataclass
class SpendPolicy:
    daily_limit_cents: int = 100_000
    daily_purchase_limit: int = 5
    max_retries: int = 3


@dataclass
class ExecutionResult:
    status: Literal["paid", "blocked", "failed", "needs_reverify"]
    reason: str
    payment_id: str | None = None
    amount_cents: int = 0


class PaymentExecutor:
    """Moves money only when (a) the mandate signature is valid, (b) the
    verifier passed, and (c) the quote being paid is byte-identical to the
    quote that was verified. Everything else is refused."""

    def __init__(self, signer: MandateSigner, gateway: PaymentGateway, store: Store,
                 policy: SpendPolicy | None = None):
        self._signer = signer
        self._gw = gateway
        self._store = store
        self._policy = policy or SpendPolicy()

    def execute(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
                verification: VerificationResult) -> ExecutionResult:
        with tracing.span("executor", **{"cg.cart_id": cart_id, "cg.mandate_id": mandate.mandate_id}) as sp:
            r = self._execute(mandate, market, cart_id, verification)
            _trace_result(sp, r)
        return r

    def _execute(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
                 verification: VerificationResult) -> ExecutionResult:
        ok, why = self._signer.verify(mandate)
        if not ok:
            return ExecutionResult("blocked", f"mandate {why}")
        if not verification.passed or verification.quote_digest is None:
            return ExecutionResult("blocked", "verification did not pass")

        # TOCTOU guard: re-quote right before paying.
        fresh = market.store_for_cart(cart_id).quote(cart_id)
        if fresh.digest() != verification.quote_digest:
            return ExecutionResult("needs_reverify", "quote changed after verification")

        prior = self._store.payment_for_mandate(mandate.mandate_id)
        if prior:  # duplicate submission: return the original, never charge twice
            return ExecutionResult("paid", "already paid (idempotent replay)", prior["payment_id"],
                                   prior["amount_cents"])

        spent, count = self._store.spend_last_24h(mandate.user_id)
        if spent + fresh.total_cents > self._policy.daily_limit_cents:
            return ExecutionResult("blocked", "daily spend limit")
        if count + 1 > self._policy.daily_purchase_limit:
            return ExecutionResult("blocked", "daily purchase-count limit")

        return self._charge(mandate, fresh.total_cents, fresh.merchant_domain, verification.quote_digest)

    def execute_user_override(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
                              approved_quote_digest: str, approved_by: str) -> ExecutionResult:
        with tracing.span("executor.user_override", **{"cg.cart_id": cart_id, "cg.approved_by": approved_by}) as sp:
            r = self._override(mandate, market, cart_id, approved_quote_digest, approved_by)
            _trace_result(sp, r)
        return r

    def _override(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
                  approved_quote_digest: str, approved_by: str) -> ExecutionResult:
        """Pay an ESCALATED cart because the user explicitly approved *this exact quote* in the UI.

        The model never reaches this path. The quote must still be byte-identical to what the user
        saw, and daily limits and one-payment-per-mandate still apply."""
        if not approved_by:
            return ExecutionResult("blocked", "override requires an explicit user approval")
        ok, why = self._signer.verify(mandate)
        if not ok:
            return ExecutionResult("blocked", f"mandate {why}")
        fresh = market.store_for_cart(cart_id).quote(cart_id)
        if fresh.digest() != approved_quote_digest:
            return ExecutionResult("needs_reverify", "quote changed after the user approved it")
        prior = self._store.payment_for_mandate(mandate.mandate_id)
        if prior:
            return ExecutionResult("paid", "already paid (idempotent replay)", prior["payment_id"],
                                   prior["amount_cents"])
        spent, count = self._store.spend_last_24h(mandate.user_id)
        if spent + fresh.total_cents > self._policy.daily_limit_cents:
            return ExecutionResult("blocked", "daily spend limit")
        if count + 1 > self._policy.daily_purchase_limit:
            return ExecutionResult("blocked", "daily purchase-count limit")
        return self._charge(mandate, fresh.total_cents, fresh.merchant_domain, approved_quote_digest)

    def _charge(self, mandate: SignedMandate, amount: int, merchant: str, digest: str) -> ExecutionResult:
        idem = hashlib.sha256(f"{mandate.mandate_id}:{digest}".encode()).hexdigest()[:32]
        last_err = ""
        for _ in range(self._policy.max_retries):
            try:
                ch = self._gw.charge(amount, mandate.currency, idem,
                                     {"mandate_id": mandate.mandate_id, "merchant": merchant})
                self._store.record_payment(mandate.mandate_id, mandate.user_id, amount, ch.payment_id, idem)
                return ExecutionResult("paid", "ok", ch.payment_id, amount)
            except PaymentTimeout as e:
                last_err = str(e)
                continue
        return ExecutionResult("failed", f"payment timed out after retries: {last_err}")


def _trace_result(sp, r: ExecutionResult) -> None:
    tracing.set_attrs(sp, **{"cg.executor.status": r.status, "cg.executor.reason": r.reason,
                             "cg.payment_id": r.payment_id, "cg.amount_usd": r.amount_cents / 100,
                             "output.value": f"{r.status}: {r.reason}"})
    if r.status in ("blocked", "failed"):
        tracing.mark_error(sp, r.reason)
