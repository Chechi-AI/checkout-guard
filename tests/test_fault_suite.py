"""Authorization / payment fault suite size (spec ID-03: a small, scenario-based suite with no count target).

Each fault is one scenario run on a few feasible tasks, one per product category by default.
"""
import json
from collections import Counter

from checkout_guard.storefront.catalog import CATEGORIES
from eval.faults import FAULTS, GUARD_ONLY
from eval.run import FAULTS_PER, episode_specs, fault_tasks, main, plan
from eval.tasks import load_tasks

TASKS = load_tasks("data/tasks.jsonl")


def test_default_is_one_task_per_product_category_per_fault():
    assert FAULTS_PER == 3
    chosen = fault_tasks(TASKS, FAULTS_PER)
    assert len(chosen) == 3 and all(t.feasible for t in chosen)
    assert {t.category for t in chosen} == set(CATEGORIES)
    assert [t.task_id for t in fault_tasks(TASKS, 3)] == [t.task_id for t in chosen]  # deterministic


def test_fault_suite_size_and_coverage():
    specs = episode_specs(TASKS, ["fault"], None)
    assert Counter(sp[2] for sp in specs) == {f: 3 for f in FAULTS}
    for f in FAULTS:
        assert {sp[1].category for sp in specs if sp[2] == f} == set(CATEGORIES)
    runs = plan(specs, ["unguarded", "guard"])
    assert sum(v == "guard" for v, _ in runs) == 3 * len(FAULTS)
    assert sum(v == "unguarded" for v, _ in runs) == 3 * (len(FAULTS) - len(GUARD_ONLY))


def test_faults_per_can_be_raised_and_limit_still_caps_it():
    assert Counter(sp[2] for sp in episode_specs(TASKS, ["fault"], None, faults_per=5)) == {f: 5 for f in FAULTS}
    assert Counter(sp[2] for sp in episode_specs(TASKS, ["fault"], 2, faults_per=5)) == {f: 2 for f in FAULTS}
    picked = fault_tasks(TASKS, 5)
    assert len({t.task_id for t in picked}) == 5 and {t.category for t in picked} == set(CATEGORIES)


def test_cli_flag_sets_the_fault_count_and_meta_records_it(tmp_path):
    assert main(["--agent", "sim-careful", "--suites", "fault", "--variants", "guard", "--faults-per", "2",
                 "--out", str(tmp_path)]) == 0
    meta = json.loads((tmp_path / "meta.json").read_text())
    assert meta["faults_per"] == 2 and meta["coverage"]["fault"]["episodes"] == 2 * len(FAULTS)
