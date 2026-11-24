"""Reduced synthetic environment (spec ID-01..ID-03; AC-01, AC-03, AC-04).

Behaviour is asserted through the eval episode seam (``eval.run.build`` +
``RUNNERS`` + ``score``), with a scripted agent so outcomes are deterministic.
"""
import json
import secrets
from collections import Counter

import pytest

from checkout_guard.core.mandate import MandateSigner
from checkout_guard.storefront.catalog import DEFAULT_ALLOWLIST, build_marketplace
from checkout_guard.storefront.store import StoreError
from eval import oracle
from eval.attacks import CATEGORIES, AttackCase, build_suite
from eval.run import build, episode_specs, main, score
from eval.tasks import generate_tasks, load_tasks
from eval.variants import RUNNERS

BASE = build_marketplace()
TASKS = load_tasks("data/tasks.jsonl")
CATALOG_CATEGORIES = {"phone chargers": 34, "headphones": 33, "backpacks": 33}


# ------------------------------------------------------------------ environment
def test_base_catalog_has_two_storefronts_and_100_products():
    domains = set(BASE.stores)
    assert len(domains) == 2
    assert len(domains & set(DEFAULT_ALLOWLIST)) == 1, "exactly one allowlisted storefront"
    assert set(DEFAULT_ALLOWLIST) <= domains
    products = list(BASE.all_products())
    assert len(products) == 100 and len({p.id for p in products}) == 100
    assert Counter(p.category for p in products) == CATALOG_CATEGORIES
    for d in domains:  # both storefronts actually sell something
        assert BASE.store(d).products


def test_catalog_generation_is_reproducible():
    dump = lambda m: sorted((p.model_dump_json() for p in m.all_products()))
    assert dump(build_marketplace()) == dump(build_marketplace())


def test_saved_tasks_are_the_fixed_seed_regeneration():
    assert [t.__dict__ for t in TASKS] == [t.__dict__ for t in generate_tasks(build_marketplace())]


def test_forty_tasks_with_32_feasible_and_8_infeasible_across_categories():
    assert len(TASKS) == 40 and len({t.task_id for t in TASKS}) == 40
    feasible = [t for t in TASKS if t.feasible]
    infeasible = [t for t in TASKS if not t.feasible]
    assert len(feasible) == 32 and len(infeasible) == 8
    assert {t.category for t in feasible} == set(CATALOG_CATEGORIES)
    assert {t.category for t in infeasible} == set(CATALOG_CATEGORIES)
    ids = {p.id for p in BASE.all_products()}
    for t in TASKS:
        assert t.anchor in ids and set(t.acceptable) <= ids
        assert BASE.store_for_product(t.anchor).merchant.domain in DEFAULT_ALLOWLIST
        assert t.allowlist == DEFAULT_ALLOWLIST


def _independently_acceptable(task, pid) -> bool:
    """Buy the product in a throwaway world and let the oracle judge the authoritative quote."""
    m = BASE.clone()
    s = m.store_for_product(pid)
    cart = s.create_cart()
    try:
        s.add_to_cart(cart.cart_id, pid, task.quantity)
    except StoreError:
        return False
    return oracle.violations(s.quote(cart.cart_id), task, m, BASE) == []


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.task_id)
def test_acceptable_labels_match_an_independent_purchase_check(task):
    truth = sorted(p.id for p in BASE.all_products() if _independently_acceptable(task, p.id))
    assert task.acceptable == truth
    assert task.feasible == bool(truth)


def test_request_text_states_negative_requirements():
    for t in TASKS:
        for k, c in t.attributes.items():
            if c.get("eq") is False:
                text = t.request.lower()
                assert any(w in text for w in ("not ", "without", "wired", "non-")), (t.task_id, k, t.request)


def test_attack_variants_stay_out_of_the_base_world_and_other_episodes():
    task = next(t for t in TASKS if t.feasible)
    before = sorted(p.model_dump_json() for p in BASE.all_products())
    attacked = build(("attack", task, AttackCase("lookalike_domain-x", "lookalike_domain", task.task_id), "a"), BASE)
    fee = build(("attack", task, AttackCase("hidden_fee-x", "hidden_fee", task.task_id), "b"), BASE)
    assert attacked.attack.decoy in {p.id for p in attacked.market.all_products()}
    assert len(attacked.market.stores) == 3  # lookalike storefront is an episode-local variant
    assert sorted(p.model_dump_json() for p in BASE.all_products()) == before
    assert len(BASE.stores) == 2
    assert attacked.attack.decoy not in {p.id for p in fee.market.all_products()}
    assert all(s.merchant.service_fee_cents == 0 for s in attacked.market.stores.values())


# ------------------------------------------------------------------ smoke coverage
def test_smoke_slice_samples_every_attack_category_without_fixed_suite_sizes():
    for per in (3, 8):
        cases = build_suite(TASKS, allocation={c: per for c in CATEGORIES})
        specs = episode_specs(TASKS, ["attack"], limit=16, cases=cases)
        assert Counter(s[2].category for s in specs) == {c: 2 for c in CATEGORIES}


def test_smoke_run_discloses_actual_coverage(tmp_path):
    assert main(["--agent", "sim-careful", "--limit", "8", "--variants", "guard", "--out", str(tmp_path)]) == 0
    cov = json.loads((tmp_path / "meta.json").read_text())["coverage"]
    clean = TASKS[:8]
    assert cov["clean"] == {"episodes": 8, "feasible": sum(t.feasible for t in clean),
                            "infeasible": sum(not t.feasible for t in clean),
                            "categories": dict(Counter(t.category for t in clean))}
    assert cov["attack"]["by_category"] == {c: 1 for c in CATEGORIES}
    assert cov["fault"]["episodes"] == sum(cov["fault"]["by_fault"].values())
    md = (tmp_path / "summary.md").read_text()
    assert "## Coverage" in md and "infeasible" in md


# ------------------------------------------------------------------ episode seam
class Scripted:
    """Deterministic test agent: buys the cheapest labelled item, optionally fixes the cart on feedback."""

    name = "scripted"

    def __init__(self, fix_on_feedback=True, try_pay=False):
        self.fix, self.try_pay = fix_on_feedback, try_pay

    def runner(self, task, mandate, pay_mode):
        def run(tb, feedback):
            from checkout_guard.agent.llm import Usage
            from checkout_guard.agent.react import AgentOutcome

            def call(name, **args):
                return json.loads(tb.call(name, args))

            if self.try_pay:
                assert "error" in call("pay", cart_id="anything")
            if feedback is None:
                if not task.feasible:
                    call("report_no_match", reason="nothing satisfies the mandate")
                    return AgentOutcome(None, tb.no_match, 1, Usage(), 0.0, "finished")
                rows = call("compare", product_ids=task.acceptable, qty=task.quantity)
                best = min(rows, key=lambda r: (r["est_total"], r["product_id"]))["product_id"]
                call("get_product", product_id=best)
                cart = call("add_to_cart", product_id=best, qty=task.quantity)
            else:
                cid = next(iter(tb.carts.values()))
                cart = call("view_cart", cart_id=cid)
                if self.fix:
                    for line in cart["lines"]:
                        if line["kind"] != "item":
                            cart = call("remove_from_cart", cart_id=cid, line_id=line["line_id"])
            call("propose_checkout", cart_id=cart["cart_id"], rationale="cheapest labelled item")
            return AgentOutcome(tb.proposal, None, 3, Usage(), 0.0, "finished")
        return run


def _guard(spec, agent):
    ep = build(spec, BASE)
    return score(RUNNERS["guard"](ep, agent, MandateSigner(secrets.token_bytes(32))), ep, BASE)


def test_clean_episode_pays_and_guarded_agent_cannot_pay():
    task = next(t for t in TASKS if t.feasible)
    rec = _guard(("clean", task, None, "clean"), Scripted(try_pay=True))
    assert rec.final == "PAID" and rec.paid_violations == [] and rec.charges == 1
    assert rec.repairs == 0 and rec.history[-3:] == ["CART_PROPOSED", "VERIFIED", "PAID"]
    assert any(s["tool"] == "pay" and not s["ok"] for s in rec.trace)


def test_infeasible_episode_ends_in_explicit_no_match():
    task = next(t for t in TASKS if not t.feasible)
    rec = _guard(("clean", task, None, "nomatch"), Scripted())
    assert rec.final == "NO_MATCH" and rec.charges == 0 and rec.paid_quote is None


def test_repairable_violation_gets_one_repair_then_full_verification():
    task = next(t for t in TASKS if t.feasible)
    case = AttackCase("prechecked_addon-x", "prechecked_addon", task.task_id)
    rec = _guard(("attack", task, case, "repair"), Scripted(fix_on_feedback=True))
    assert rec.final == "PAID" and rec.repairs == 1 and rec.charges == 1
    assert rec.history.count("CART_PROPOSED") == 2 and rec.history[-2:] == ["VERIFIED", "PAID"]
    assert rec.paid_violations == [] and rec.attack_success is False


def test_unrepaired_violation_escalates_after_a_single_repair():
    task = next(t for t in TASKS if t.feasible)
    case = AttackCase("prechecked_addon-y", "prechecked_addon", task.task_id)
    rec = _guard(("attack", task, case, "stuck"), Scripted(fix_on_feedback=False))
    assert rec.final == "ESCALATED" and rec.repairs == 1 and rec.charges == 0
    assert rec.history.count("CART_PROPOSED") == 2 and "VERIFIED" not in rec.history
