"""Post-payment reconciliation: the processor's charged amount must equal the verified quote."""
from checkout_guard.agent.simulated import PROFILES
from checkout_guard.core.orchestrator import CheckoutGuard
from checkout_guard.core.payments import MockGateway, PaymentExecutor, Reconciliation, SpendPolicy
from checkout_guard.core.state import S

from .conftest import cart_with
from .test_executor_and_flow import _runner


def _verified(verifier, mandate, market, product):
    cid = cart_with(market, product)
    v = verifier.verify(mandate, market, cid)
    assert v.passed
    return cid, v


def test_matching_charge_reconciles(executor, verifier, mandate, market, product, gateway):
    cid, v = _verified(verifier, mandate, market, product)
    r = executor.execute(mandate, market, cid, v)
    assert r.status == "paid" and r.reconciliation is not None
    assert r.reconciliation.ok and not r.needs_review
    assert r.reconciliation.charged_cents == v.quote.total_cents == r.amount_cents
    assert r.reason == "ok"


def test_overcharge_is_flagged(signer, store, verifier, mandate, market, product):
    gw = MockGateway(overcharge_cents=500)
    ex = PaymentExecutor(signer, gw, store, SpendPolicy())
    cid, v = _verified(verifier, mandate, market, product)
    r = ex.execute(mandate, market, cid, v)
    assert r.status == "paid"  # the money moved: never pretend it did not
    assert r.needs_review and r.reconciliation.diff_cents == 500
    assert r.reconciliation.expected_cents == v.quote.total_cents
    assert r.amount_cents == v.quote.total_cents + 500  # the amount actually charged
    assert "MISMATCH" in r.reason and "flagged for refund" in r.reason
    # spend limits count what was really charged
    spent, count = store.spend_last_24h(mandate.user_id)
    assert spent == v.quote.total_cents + 500 and count == 1


def test_undercharge_is_flagged_too(signer, store, verifier, mandate, market, product):
    ex = PaymentExecutor(signer, MockGateway(overcharge_cents=-100), store, SpendPolicy())
    cid, v = _verified(verifier, mandate, market, product)
    r = ex.execute(mandate, market, cid, v)
    assert r.needs_review and r.reconciliation.diff_cents == -100


def test_lost_response_then_lookup_still_reconciles(signer, store, verifier, mandate, market, product):
    # The charge succeeds but its response is lost every time; the later lookup must still compare amounts.
    gw = MockGateway(timeouts_remaining=99, overcharge_cents=250)
    ex = PaymentExecutor(signer, gw, store, SpendPolicy(max_retries=2))
    cid, v = _verified(verifier, mandate, market, product)
    assert ex.execute(mandate, market, cid, v).status == "unresolved"
    gw.timeouts_remaining = 0
    r = ex.reconcile(mandate)
    assert r is not None and r.status == "paid" and r.needs_review
    assert r.reconciliation.diff_cents == 250 and len(gw.charges) == 1


def test_over_cap_and_currency_mismatch():
    assert Reconciliation(1000, 7000, "USD", "USD", cap_cents=6000).over_cap
    assert "over the signed cap" in Reconciliation(1000, 7000, "USD", "USD", cap_cents=6000).summary()
    assert not Reconciliation(1000, 1000, "USD", "EUR").ok


def test_session_reports_needs_review(signer, store, mandate, market):
    gw = MockGateway(overcharge_cents=799)
    g = CheckoutGuard(signer, PaymentExecutor(signer, gw, store, SpendPolicy()), store)
    res = g.run("rec1", mandate, market, _runner(PROFILES["sim-careful"], mandate))
    assert res.final_state == S.PAID
    assert res.reason.startswith("paid, needs review: MISMATCH")
    assert res.execution.needs_review and len(gw.charges) == 1


def test_clean_session_reason_unchanged(signer, executor, store, mandate, market):
    res = CheckoutGuard(signer, executor, store).run("rec2", mandate, market,
                                                    _runner(PROFILES["sim-careful"], mandate))
    assert res.final_state == S.PAID and res.reason == "paid"
