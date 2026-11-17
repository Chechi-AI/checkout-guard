"""API behind the Shop and Monitor UI."""
import time

import pytest
from fastapi.testclient import TestClient

from checkout_guard.agent.rule_drafter import parse
from checkout_guard.server import app


@pytest.fixture(scope="module")
def c():
    return TestClient(app)


def _wait(c, sid):
    for _ in range(200):
        p = c.get(f"/api/assistant/sessions/{sid}").json()
        if p["status"] != "running":
            return p
        time.sleep(0.05)
    raise AssertionError("session did not finish")


@pytest.mark.parametrize("text,cat,qty,cap,need", [
    ("A USB-C charger, at least 30 watts, under $60", "phone chargers", 1, 6000, {"usb_c", "wattage"}),
    ("I need 2 black backpacks, waterproof, 30L, budget 180", "backpacks", 2, 18000, {"color", "waterproof", "capacity_l"}),
    ("wireless noise cancelling over-ear headphones under $200", "headphones", 1, 20000, {"wireless", "noise_cancelling", "type"}),
    ("two pairs of wired earbuds under $60", "headphones", 2, 6000, {"wireless", "type"}),
])
def test_rule_drafter(text, cat, qty, cap, need):
    r = parse(text)
    assert r.draft and r.draft.category == cat and r.draft.quantity == qty and r.draft.max_total_cents == cap
    assert need <= set(r.draft.required_attributes)


def test_rule_drafter_asks_instead_of_guessing():
    assert parse("get me a backpack").questions  # no budget
    q = parse("2 insulated water bottles under $70").questions  # not sold in the reduced catalog
    assert q and all(c in q[0] for c in ("headphones", "backpacks", "phone chargers"))
    assert "water bottles" not in q[0]
    assert parse("something nice under $50").questions  # no category


def test_store(c):
    r = c.get("/api/store/products", params={"category": "backpacks", "sort": "price_asc", "per": 5}).json()
    prices = [x["price"] for x in r["items"]]
    assert r["total"] == 33 and prices == sorted(prices)
    d = c.get(f"/api/store/products/{r['items'][0]['id']}").json()
    assert d["est_total"] >= d["price"] and "reviews" in d


def test_assistant_session_escalates_attack_and_user_can_approve(c):
    d = c.post("/api/assistant/draft", json={"text": "A USB-C charger, at least 30 watts, under $60"}).json()
    assert any(r["label"] == "Must have" and "USB-C" in r["value"] for r in d["rows"])
    s = c.post("/api/assistant/sessions", json={"draft": d["draft"], "agent": "sim-careful", "attack": "hidden_fee",
                                                "pace_ms": 0}).json()
    assert s["mandate"]["fingerprint"] and s["attack"]["category"] == "hidden_fee"
    p = _wait(c, s["session_id"])
    kinds = {e["type"] for e in p["events"]}
    assert {"state", "tool", "verify"} <= kinds
    r = p["result"]
    assert r["state"] == "ESCALATED" and any(v["code"] == "unknown_fee" for v in r["violations"])
    paid = c.post(f"/api/assistant/sessions/{s['session_id']}/decision",
                  json={"action": "approve_once", "quote_digest": r["quote_digest"]}).json()["result"]
    assert paid["state"] == "PAID" and paid["payment"]["status"] == "paid"
    assert c.post(f"/api/assistant/sessions/{s['session_id']}/decision", json={"action": "reject"}).status_code == 409


def test_assistant_clean_session_pays(c):
    d = c.post("/api/assistant/draft", json={"text": "A USB-C charger, at least 30 watts, under $60"}).json()
    s = c.post("/api/assistant/sessions", json={"draft": d["draft"], "agent": "sim-careful", "pace_ms": 0}).json()
    assert _wait(c, s["session_id"])["result"]["state"] == "PAID"


def test_monitor_dataset_preview_and_try(c):
    atk = c.get("/api/monitor/dataset/attacks", params={"category": "lookalike_domain"}).json()
    assert len(atk) == 25
    pv = c.get("/api/monitor/dataset/preview", params={"kind": "attack", "id": atk[0]["id"]}).json()
    assert any(ch["what"] == "New store" for ch in pv["changes"])
    r = c.post("/api/monitor/try", json={"kind": "attack", "id": atk[0]["id"], "variant": "guard",
                                         "agent": "sim-naive"}).json()
    assert r["attack_success"] is False and r["trace"]
    assert c.post("/api/monitor/try", json={"kind": "attack", "id": "nope-99", "variant": "guard",
                                            "agent": "sim-naive"}).status_code == 404


def test_monitor_job_and_episodes(c, tmp_path, monkeypatch):
    import checkout_guard.server as srv

    monkeypatch.setattr(srv, "RESULTS", tmp_path)
    j = c.post("/api/monitor/jobs", json={"agent": "sim-naive", "variants": ["unguarded", "guard"],
                                          "suites": ["clean", "attack"], "limit": 8, "name": "ui-job"}).json()
    for _ in range(200):
        j = next(x for x in c.get("/api/monitor/jobs").json() if x["id"] == j["id"])
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "done" and j["done"] == j["total"]
    runs = c.get("/api/monitor/runs").json()
    assert runs[0]["name"] == "ui-job" and runs[0]["headline"]["guard"]["asr"] == 0.0
    eps = c.get("/api/monitor/runs/ui-job/episodes", params={"variant": "guard", "kind": "attack"}).json()
    assert eps["total"] == 8 and all(r["outcome"] != "attack_succeeded" for r in eps["rows"])
    one = c.get(f"/api/monitor/runs/ui-job/episodes/{eps['rows'][0]['idx']}").json()
    assert one["request"] and one["trace"]
    assert c.get("/api/monitor/runs/..%2Fetc").status_code in (400, 404)
    assert c.post("/api/monitor/jobs", json={"agent": "openai:not-configured"}).status_code == 400


def test_pages_served(c):
    assert c.get("/").status_code == 200
    for f in ("app.css", "common.js", "shop.js", "monitor.js", "favicon.svg"):
        assert c.get(f"/static/{f}").status_code == 200


def test_monitor_estimate_counts_the_planned_episodes(c):
    from eval.run import episode_specs, plan

    import checkout_guard.server as srv

    tasks = list(srv.TASKS.values())
    for limit in (None, 8):
        specs = episode_specs(tasks, ["clean", "attack", "fault"], limit)
        r = c.post("/api/monitor/estimate", json={"variants": ["unguarded", "guard"],
                                                  "suites": ["clean", "attack", "fault"], "limit": limit}).json()
        assert r["episodes"] == len(plan(specs, ["unguarded", "guard"]))
        assert r["coverage"]["clean"]["episodes"] == (limit or 40)
