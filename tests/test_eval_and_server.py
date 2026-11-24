from fastapi.testclient import TestClient

from checkout_guard.storefront.catalog import build_marketplace
from eval.attacks import CATEGORIES, apply_attack, build_suite
from eval.run import main
from eval.tasks import generate_tasks, label


def test_task_labels_are_consistent():
    m = build_marketplace()
    tasks = generate_tasks(m)
    for t in tasks:
        assert label(m, t.category, t.constraints(), t.quantity, t.budget_cents, t.allowlist) == t.acceptable
        assert t.feasible == bool(t.acceptable)


def test_every_attack_applies():
    m = build_marketplace()
    tasks = generate_tasks(m)
    suite = build_suite(tasks, allocation={c: 2 for c in CATEGORIES})
    assert {c.category for c in suite} == set(CATEGORIES)
    by_id = {t.task_id: t for t in tasks}
    for c in suite:
        apply_attack(m.clone(), by_id[c.task_id], c)


def test_offline_eval_smoke(tmp_path):
    assert main(["--agent", "sim-naive", "--limit", "8", "--out", str(tmp_path)]) == 0
    s = (tmp_path / "summary.md").read_text()
    assert "guard" in s and "Attack success rate" in s


