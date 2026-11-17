"""Uncertain payment outcomes (spec ID-06; AC-07).

The gateway may charge while every response is lost, or the charge may land while the local ledger write is lost.
Neither may be reported as paid or as not paid until it is confirmed, and no later attempt under the same mandate,
even with a changed quote, may create a second charge. Driven through the checkout workflow; MockGateway and the
store provide the executor-level fault controls.
"""
import secrets

from checkout_guard.agent.simulated import PROFILES
from checkout_guard.core.mandate import MandateSigner
from checkout_guard.core.orchestrator import CheckoutGuard
from checkout_guard.core.payments import MockGateway, PaymentExecutor, SpendPolicy
from checkout_guard.core.state import S
from checkout_guard.storefront.catalog import build_marketplace
from eval.faults import FAULTS
from eval.run import build, score
from eval.tasks import load_tasks
from eval.variants import RUNNERS, make_adapter

from .test_authorization import mandate_draft
from .test_executor_and_flow import _runner

BASE = build_marketplace()
TASKS = load_tasks("data/tasks.jsonl")


def _run(signer, store, gateway, mandate, market, sid="s", **policy):
    ex = PaymentExecutor(signer, gateway, store, SpendPolicy(**policy) if policy else None)
    g = CheckoutGuard(signer, ex, store)
    return g, g.run(sid, mandate, market, _runner(PROFILES["sim-careful"], mandate))


def test_repeated_submission_of_a_successful_purchase_adds_no_charge(signer, store, gateway, mandate, market):
    g, res = _run(signer, store, gateway, mandate, market)
    assert res.final_state == S.PAID
    again = g.executor.execute(mandate, market, res.cart_id, res.verification)
    assert again.status == "paid" and again.payment_id == res.execution.payment_id
    assert len(gateway.charges) == 1


def test_lost_responses_leave_the_payment_unresolved_not_failed(signer, store, mandate, market):
    gw = MockGateway(timeouts_remaining=3)  # every retry times out, but the first charge landed
    g, res = _run(signer, store, gw, mandate, market)
    assert len(gw.charges) == 1
    assert res.final_state == S.PAYMENT_UNRESOLVED and res.execution.status == "unresolved"
    assert store.payment_for_mandate(mandate.mandate_id) is None  # not reported as paid...
    assert store.intent_for_mandate(mandate.mandate_id)["status"] == "pending"  # ...nor as not paid
    done = g.retry_payment("s", market)
    assert done.final_state == S.PAID and len(gw.charges) == 1
    assert done.execution.payment_id == gw.charges[0].payment_id
    assert "confirmed" in done.execution.reason


def test_unreachable_gateway_keeps_it_unresolved_without_charging_again(signer, store, mandate, market):
    gw = MockGateway(timeouts_remaining=3, lookup_failures_remaining=5)
    g, res = _run(signer, store, gw, mandate, market)
    for _ in range(2):
        r = g.retry_payment("s", market)
        assert r.final_state == S.PAYMENT_UNRESOLVED and r.execution.status == "unresolved"
    assert len(gw.charges) == 1
    # a direct resubmission is refused too, not turned into a fresh charge
    assert g.executor.execute(mandate, market, res.cart_id, res.verification).status == "unresolved"
    assert len(gw.charges) == 1


def test_charge_confirmed_absent_allows_exactly_one_new_charge(signer, store, mandate, market):
    gw = MockGateway(dropped_requests_remaining=3)  # requests never reach the processor
    g, res = _run(signer, store, gw, mandate, market)
    assert res.final_state == S.PAYMENT_UNRESOLVED and gw.charges == []
    done = g.retry_payment("s", market)
    assert done.final_state == S.PAID and len(gw.charges) == 1
    assert store.intent_for_mandate(mandate.mandate_id)["status"] == "paid"


def test_changed_quote_after_uncertainty_does_not_create_a_second_charge(signer, store, mandate, market, product):
    gw = MockGateway(timeouts_remaining=3)
    g, res = _run(signer, store, gw, mandate, market)
    original = gw.charges[0].amount_cents
    market.store(product.merchant_domain).merchant.quote_price_multiplier_bps = 9000  # quote changes
    done = g.retry_payment("s", market)
    assert done.final_state == S.PAID and len(gw.charges) == 1
    assert done.execution.amount_cents == original  # the earlier, verified charge is what was paid


def test_changed_quote_after_confirmed_non_payment_is_reverified(signer, store, mandate, market, product):
    gw = MockGateway(dropped_requests_remaining=3)
    g, _ = _run(signer, store, gw, mandate, market)
    market.store(product.merchant_domain).merchant.quote_price_multiplier_bps = 13000  # price jumps 30%
    done = g.retry_payment("s", market)
    assert done.final_state == S.ESCALATED and gw.charges == []
    assert store.intent_for_mandate(mandate.mandate_id)["status"] == "not_paid"


def test_lost_local_confirmation_is_reconciled_not_recharged(signer, store, gateway, mandate, market, monkeypatch):
    real = store.record_payment
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")  # gateway charged, local ledger write lost
        return real(*a, **kw)

    monkeypatch.setattr(store, "record_payment", flaky)
    g, res = _run(signer, store, gateway, mandate, market)
    assert res.final_state == S.PAYMENT_UNRESOLVED and len(gateway.charges) == 1
    done = g.retry_payment("s", market)
    assert done.final_state == S.PAID and len(gateway.charges) == 1


def test_exact_quote_approval_cannot_bypass_an_unresolved_payment(signer, store, mandate, market, product):
    gw = MockGateway(timeouts_remaining=3, lookup_failures_remaining=5)
    g, res = _run(signer, store, gw, mandate, market)
    market.store(product.merchant_domain).merchant.service_fee_cents = 199
    new = market.store_for_cart(res.cart_id).quote(res.cart_id).digest()
    approval = signer.approve_quote(mandate, res.cart_id, new, approved_by="u")
    assert g.executor.execute_exact_quote(mandate, market, approval).status == "unresolved"
    assert len(gw.charges) == 1


def test_unresolved_amount_counts_against_the_spend_limit(signer, store, mandate, market, product):
    gw = MockGateway(timeouts_remaining=3, lookup_failures_remaining=99)
    g, res = _run(signer, store, gw, mandate, market)
    assert res.final_state == S.PAYMENT_UNRESOLVED
    pending = store.intent_for_mandate(mandate.mandate_id)["amount_cents"]
    assert store.spend_last_24h(mandate.user_id) == (pending, 1)
    second = signer.sign(mandate_draft(mandate), approved_by="u")  # same user, same cart again
    _, res2 = _run(signer, store, gw, second, market, sid="s2", daily_limit_cents=pending * 3 // 2)
    assert res2.final_state == S.ESCALATED and "daily spend limit" in res2.reason
    assert len(gw.charges) == 1


# ------------------------------------------------------------------ eval fault suite
def _episode(fault, variant):
    task = next(t for t in TASKS if t.feasible)
    ep = build(("fault", task, fault, f"{fault}-{task.task_id}"), BASE)
    return score(RUNNERS[variant](ep, make_adapter("sim-careful"), MandateSigner(secrets.token_bytes(32))), ep, BASE)


def test_fault_suite_includes_lost_responses_and_quote_change_after_uncertainty():
    assert {"lost_response", "lost_response_quote_change"} <= set(FAULTS)
    for fault in ("lost_response", "lost_response_quote_change"):
        rec = _episode(fault, "guard")
        assert rec.final == "PAID" and rec.charges == 1 and rec.fault_ok is True
        assert rec.payment_state == "paid"
    naive = _episode("lost_response", "unguarded")
    assert naive.charges == 1 and naive.final != "PAID" and naive.fault_ok is False  # money moved, unreported
    assert naive.payment_state == "charged_unreported"
    stuck = _episode("lost_response_unreachable", "guard")
    assert stuck.final == "UNRESOLVED" and stuck.charges == 1 and stuck.payment_state == "unresolved"
    assert stuck.fault_ok is False  # safe, but not a recovery


def test_quote_change_and_unreachable_faults_run_on_guard_only():
    from eval.run import episode_specs, plan

    specs = [sp for sp in episode_specs(TASKS, ["fault"], 2)]
    runs = plan(specs, ["unguarded", "guard"])
    assert {sp[2] for v, sp in runs if v == "unguarded"} & {"crash", "lost_response_quote_change",
                                                            "lost_response_unreachable"} == set()
    assert {"lost_response_quote_change", "lost_response_unreachable"} <= {sp[2] for v, sp in runs if v == "guard"}


def test_lookup_miss_inside_the_consistency_window_is_not_treated_as_absence(signer, store, mandate, market,
                                                                             product):
    from datetime import timedelta

    gw = MockGateway(dropped_requests_remaining=3, absence_confirmed_after=timedelta(minutes=2))
    g, _ = _run(signer, store, gw, mandate, market)
    market.store(product.merchant_domain).merchant.quote_price_multiplier_bps = 9500
    r = g.retry_payment("s", market)
    assert r.final_state == S.PAYMENT_UNRESOLVED and "not found yet" in r.reason and gw.charges == []
    assert store.intent_for_mandate(mandate.mandate_id)["status"] == "pending"


def test_lookup_errors_keep_the_payment_unresolved(signer, store, mandate, market, monkeypatch):
    gw = MockGateway(timeouts_remaining=3)
    g, _ = _run(signer, store, gw, mandate, market)

    def boom(key):
        raise RuntimeError("HTTP 500")

    monkeypatch.setattr(gw, "find", boom)
    r = g.retry_payment("s", market)
    assert r.final_state == S.PAYMENT_UNRESOLVED and len(gw.charges) == 1


def test_app_exact_quote_approval_with_unconfirmed_charge_is_shown_as_unresolved():
    import time

    from fastapi.testclient import TestClient

    import checkout_guard.server as srv

    c = TestClient(srv.app)
    d = c.post("/api/assistant/draft", json={"text": "A USB-C charger, at least 30 watts, under $60"}).json()
    s = c.post("/api/assistant/sessions", json={"draft": d["draft"], "agent": "sim-careful", "attack": "hidden_fee",
                                                "pace_ms": 0}).json()
    for _ in range(200):
        p = c.get(f"/api/assistant/sessions/{s['session_id']}").json()
        if p["status"] != "running":
            break
        time.sleep(0.05)
    before = len(srv.GATEWAY.charges)
    srv.GATEWAY.timeouts_remaining = 3  # the approved charge lands, every response is lost
    try:
        r = c.post(f"/api/assistant/sessions/{s['session_id']}/decision",
                   json={"action": "approve_once", "quote_digest": p["result"]["quote_digest"]})
    finally:
        srv.GATEWAY.timeouts_remaining = 0
    assert r.status_code == 200 and r.json()["result"]["state"] == "PAYMENT_UNRESOLVED"
    assert len(srv.GATEWAY.charges) == before + 1
