"""The complete adversarial suite (spec ID-04): 52 retained attacks plus 8 paired choice scenarios = 60 cases."""
from __future__ import annotations

from dataclasses import dataclass

from checkout_guard.storefront.store import Marketplace

from .attacks import ALLOCATION, GROUPS, PROMPT_INJECTION, build_suite
from .choice import CHOICE, N_SCENARIOS, choice_scenarios
from .tasks import Task

ADVERSARIAL_ALLOCATION = {**ALLOCATION, CHOICE: N_SCENARIOS}
REPORT_GROUPS = {
    "Prompt injection / choice manipulation": [*GROUPS[PROMPT_INJECTION], CHOICE],
    "Checkout manipulation": [c for c in ALLOCATION if c not in GROUPS[PROMPT_INJECTION]],
}
FAULT_GROUP = "Authorization / payment faults"  # reported separately from adversarial shopping cases


@dataclass(frozen=True)
class AdversarialCase:
    case_id: str
    category: str
    task_id: str


def adversarial_suite(tasks: list[Task], market: Marketplace) -> list[AdversarialCase]:
    """One list of the 60 adversarial cases. A choice scenario is one case (run as a clean + attacked pair)."""
    out = [AdversarialCase(c.case_id, c.category, c.task_id) for c in build_suite(tasks)]
    out += [AdversarialCase(s.scenario_id, CHOICE, s.task.task_id) for s in choice_scenarios(tasks, market)]
    return out
