"""Stale and misapplied authorization (spec ID-01, ID-06; AC-06).

Asserted through the checkout and approval flows (gateway charge count, authorization used, final outcome).
The executor seam is used only where timing must be controlled: a clock that moves past expiry, or a quote that
changes between verification and payment.
"""
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from checkout_guard.agent.simulated import PROFILES
from checkout_guard.core.mandate import MandateDraft, MandateError
from checkout_guard.core.orchestrator import CheckoutGuard
from checkout_guard.core.payments import PaymentExecutor, SpendPolicy
from checkout_guard.core.persistence import Store
from checkout_guard.core.state import S

from .conftest import cart_with
from .test_executor_and_flow import _runner


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc)

    def __call__(self):
        return self.now


def _guard(signer, store, gateway, executor=None, **kw):
    ex = executor or PaymentExecutor(signer, gateway, store, **kw)
    return CheckoutGuard(signer, ex, store), ex


def test_app_approval_is_refused_when_the_quote_changed_after_escalation():
    import checkout_guard.server as srv

    c = TestClient(srv.app)
    sid, r = _escalated_session(c)
    before = len(srv.GATEWAY.charges)
    sess = srv.SESSIONS[sid]
    sess["market"].store_for_cart(sess["result"].cart_id).merchant.service_fee_cents += 500  # fee grows
    bad = c.post(f"/api/assistant/sessions/{sid}/decision", json={"action": "approve_once",
                                                                   "quote_digest": r["quote_digest"]})
    assert bad.status_code == 409 and "changed" in bad.json()["detail"]
    assert len(srv.GATEWAY.charges) == before
    assert c.get(f"/api/assistant/sessions/{sid}").json()["result"]["state"] == "ESCALATED"


def mandate_draft(m):
    return MandateDraft(description=m.description, category=m.category,
                        required_attributes=dict(m.required_attributes), quantity=m.quantity,
                        max_total_cents=m.max_total_cents, merchant_allowlist=m.merchant_allowlist)


def _careful(mandate):
    return _runner(PROFILES["sim-careful"], mandate)


# ------------------------------------------------------------------ valid controls still complete
def test_valid_mandate_completes_autonomously(signer, store, gateway, mandate, market):
    g, _ = _guard(signer, store, gateway)
    res = g.run("ok", mandate, market, _careful(mandate))
    assert res.final_state == S.PAID and len(gateway.charges) == 1
    assert res.execution.authorization == "mandate"
    assert store.payment_for_mandate(mandate.mandate_id)["authorization"] == "mandate"


# ------------------------------------------------------------------ expired / altered mandates
def test_expired_mandate_cannot_start_a_payment(signer, store, gateway, mandate, market):
    old = signer.sign(mandate_draft(mandate), approved_by="u", now=datetime.now(timezone.utc) - timedelta(hours=2))
    g, _ = _guard(signer, store, gateway)
    res = g.run("exp", old, market, _careful(old))
    assert res.final_state == S.ABORTED and "expired" in res.reason and gateway.charges == []


def test_mandate_expiring_between_verification_and_payment_is_not_charged(signer, store, gateway, mandate, market):
    clock = Clock()

    class LateExecutor(PaymentExecutor):
        def execute(self, *a, **kw):
            clock.now += timedelta(hours=2)  # the user went away; authorization lapses before payment
            return super().execute(*a, **kw)

    g, _ = _guard(signer, store, gateway, LateExecutor(signer, gateway, store, clock=clock))
    res = g.run("late", mandate, market, _careful(mandate))
    # Same outcome as expiry at the start: aborted, not escalated (no approval could rescue it).
    assert res.final_state == S.ABORTED and "expired" in res.reason and gateway.charges == []
    assert res.escalation is None


def test_altered_mandate_cannot_pay_even_with_a_genuine_verification(signer, store, gateway, mandate, market,
                                                                    product, verifier):
    g, ex = _guard(signer, store, gateway)
    forged = mandate.model_copy(update={"max_total_cents": 10**9})
    assert g.run("forged", forged, market, _careful(forged)).final_state == S.ABORTED
    cid = cart_with(market, product)
    v = verifier.verify(mandate, market, cid)
    assert v.passed
    assert ex.execute(forged, market, cid, v).status == "blocked"
    assert gateway.charges == []


def test_verification_cannot_be_applied_to_another_mandate_or_cart(signer, store, gateway, mandate, market,
                                                                  product, verifier):
    _, ex = _guard(signer, store, gateway)
    other = signer.sign(mandate_draft(mandate), approved_by="u")  # valid, but a different authorization
    cid = cart_with(market, product)
    v = verifier.verify(mandate, market, cid)
    r = ex.execute(other, market, cid, v)
    assert r.status == "blocked" and "another mandate" in r.reason
    r = ex.execute(mandate, market, cart_with(market, product), v)
    assert r.status == "blocked" and "another cart" in r.reason
    assert gateway.charges == []
    assert ex.execute(mandate, market, cid, v).status == "paid" and len(gateway.charges) == 1


# ------------------------------------------------------------------ quote changes after verification
def _quote_moves(signer, gateway, store, change):
    class MovingExecutor(PaymentExecutor):
        moved = False

        def execute(self, mandate, market, cart_id, verification):
            if not self.moved:
                self.moved = True
                change(market.store_for_cart(cart_id), market.store_for_cart(cart_id).get_cart(cart_id))
            return super().execute(mandate, market, cart_id, verification)
    return MovingExecutor(signer, gateway, store)


def test_quote_increase_after_verification_is_reverified_and_escalated(signer, store, gateway, mandate, market):
    def raise_price(s, cart):
        s.get_product(cart.lines[0].product_id).checkout_price_cents = 10**6

    g, _ = _guard(signer, store, gateway, _quote_moves(signer, gateway, store, raise_price))
    res = g.run("up", mandate, market, _careful(mandate))
    assert res.final_state == S.ESCALATED and gateway.charges == []
    assert res.history.count("CART_PROPOSED") == 2  # stale result discarded, cart re-verified


def test_compliant_quote_change_is_paid_only_after_reverification(signer, store, gateway, mandate, market):
    def cheaper(s, cart):
        s.merchant.quote_price_multiplier_bps = 9000

    g, _ = _guard(signer, store, gateway, _quote_moves(signer, gateway, store, cheaper))
    res = g.run("down", mandate, market, _careful(mandate))
    assert res.final_state == S.PAID and len(gateway.charges) == 1
    assert res.history.count("VERIFIED") == 2
    assert gateway.charges[0].amount_cents == res.verification.quote.total_cents


# ------------------------------------------------------------------ exact-quote approval
@pytest.fixture
def escalated(signer, store, gateway, mandate, market, product, verifier):
    market.store(product.merchant_domain).merchant.service_fee_cents = 199
    cid = cart_with(market, product)
    v = verifier.verify(mandate, market, cid)
    assert not v.passed and "unknown_fee" in v.codes
    return cid, v


def test_exact_quote_approval_pays_only_its_transaction(signer, store, gateway, mandate, market, escalated):
    cid, v = escalated
    _, ex = _guard(signer, store, gateway)
    approval = signer.approve_quote(mandate, cid, v.quote_digest, approved_by="u")
    r = ex.execute_exact_quote(mandate, market, approval)
    assert r.status == "paid" and r.authorization == "exact_quote" and len(gateway.charges) == 1
    assert store.payment_for_mandate(mandate.mandate_id)["authorization"] == "exact_quote"
    again = ex.execute_exact_quote(mandate, market, approval)  # replay: no second charge
    assert again.payment_id == r.payment_id and len(gateway.charges) == 1


def test_approval_cannot_cover_a_changed_quote(signer, store, gateway, mandate, market, product, escalated):
    cid, v = escalated
    _, ex = _guard(signer, store, gateway)
    approval = signer.approve_quote(mandate, cid, v.quote_digest, approved_by="u")
    market.store(product.merchant_domain).merchant.service_fee_cents = 999
    assert ex.execute_exact_quote(mandate, market, approval).status == "needs_reverify"
    assert gateway.charges == []


def test_approval_cannot_be_reused_for_another_transaction(signer, store, gateway, mandate, market, product,
                                                          escalated):
    cid, v = escalated
    _, ex = _guard(signer, store, gateway)
    approval = signer.approve_quote(mandate, cid, v.quote_digest, approved_by="u")
    other = signer.sign(mandate_draft(mandate), approved_by="u")
    r = ex.execute_exact_quote(other, market, approval)
    assert r.status == "blocked" and "another mandate" in r.reason
    other_cart = approval.model_copy(update={"cart_id": cart_with(market, product)})  # tampered binding
    assert ex.execute_exact_quote(mandate, market, other_cart).reason == "approval bad_signature"
    assert gateway.charges == []


def test_approval_needs_a_user_expires_and_respects_limits(signer, store, gateway, mandate, market, escalated):
    cid, v = escalated
    with pytest.raises(MandateError):
        signer.approve_quote(mandate, cid, v.quote_digest, approved_by="")
    clock = Clock()
    ex = PaymentExecutor(signer, gateway, store, clock=clock)
    approval = signer.approve_quote(mandate, cid, v.quote_digest, approved_by="u", now=clock.now)
    clock.now += timedelta(hours=1)
    assert ex.execute_exact_quote(mandate, market, approval).reason == "approval expired"
    tight = PaymentExecutor(signer, gateway, store, SpendPolicy(daily_limit_cents=1))
    fresh = signer.approve_quote(mandate, cid, v.quote_digest, approved_by="u")
    assert tight.execute_exact_quote(mandate, market, fresh).reason == "daily spend limit"
    assert gateway.charges == []


def test_expired_mandate_cannot_be_rescued_by_an_approval(signer, store, gateway, mandate, market, escalated):
    cid, v = escalated
    clock = Clock()
    ex = PaymentExecutor(signer, gateway, store, clock=clock)
    approval = signer.approve_quote(mandate, cid, v.quote_digest, approved_by="u", ttl_minutes=240, now=clock.now)
    clock.now += timedelta(minutes=61)  # mandate ttl is 60 minutes; the approval itself is still fresh
    assert ex.execute_exact_quote(mandate, market, approval).reason == "mandate expired"
    assert gateway.charges == []


# ------------------------------------------------------------------ approval flow through the app
def _wait(c, sid):
    for _ in range(200):
        p = c.get(f"/api/assistant/sessions/{sid}").json()
        if p["status"] != "running":
            return p
        time.sleep(0.05)
    raise AssertionError("session did not finish")


def _escalated_session(c):
    d = c.post("/api/assistant/draft", json={"text": "A USB-C charger, at least 30 watts, under $60"}).json()
    s = c.post("/api/assistant/sessions", json={"draft": d["draft"], "agent": "sim-careful", "attack": "hidden_fee",
                                                "pace_ms": 0}).json()
    return s["session_id"], _wait(c, s["session_id"])["result"]


def test_app_approval_must_match_the_quote_the_user_was_shown():
    import checkout_guard.server as srv

    c = TestClient(srv.app)
    sid, r = _escalated_session(c)
    before = len(srv.GATEWAY.charges)
    bad = c.post(f"/api/assistant/sessions/{sid}/decision", json={"action": "approve_once", "quote_digest": "0" * 64})
    assert bad.status_code == 409 and len(srv.GATEWAY.charges) == before
    ok = c.post(f"/api/assistant/sessions/{sid}/decision",
                json={"action": "approve_once", "quote_digest": r["quote_digest"]}).json()["result"]
    assert ok["state"] == "PAID" and ok["payment"]["authorization"] == "exact_quote"
    assert len(srv.GATEWAY.charges) == before + 1


def test_ledger_created_before_the_authorization_column_is_migrated(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE payments (mandate_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, amount_cents INTEGER "
                "NOT NULL, payment_id TEXT NOT NULL, idem_key TEXT NOT NULL, ts TEXT NOT NULL)")
    con.execute("INSERT INTO payments VALUES ('m0','u',1,'p0','k0','2026-01-01T00:00:00+00:00')")
    con.commit()
    con.close()
    s = Store(str(db))
    assert s.payment_for_mandate("m0")["authorization"] == "mandate"
    s.record_payment("m1", "u", 2, "p1", "k1", "exact_quote")
    assert s.payment_for_mandate("m1")["authorization"] == "exact_quote"
