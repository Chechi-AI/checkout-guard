"""Natural-language request -> MandateDraft (the clarification step).

The LLM only *proposes* a draft. Pydantic validates it against the schema,
the user sees it rendered and approves or edits it, and only then does the
deterministic MandateSigner sign it. If the request is missing something the
mandate needs (budget, a size for shoes...), the drafter returns questions
instead of guessing.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from ..core.mandate import MandateDraft
from ..storefront.catalog import DEFAULT_ALLOWLIST
from .llm import LLM

ATTRIBUTE_SCHEMA = {
    "headphones": {"type": "over-ear|in-ear|on-ear", "wireless": "bool", "noise_cancelling": "bool",
                   "battery_hours": "int (use min)", "water_resistant": "bool", "color": "str"},
    "running shoes": {"gender": "men|women", "size": "number (eq)", "width": "regular|wide", "color": "str",
                      "trail": "bool"},
    "backpacks": {"capacity_l": "int (use min)", "laptop_sleeve": "bool", "waterproof": "bool", "color": "str"},
    "coffee makers": {"type": "drip|espresso|pour-over|single-serve", "capacity_cups": "int (use min)",
                      "programmable": "bool", "color": "str"},
    "phone chargers": {"wattage": "int (use min)", "ports": "int (use min)", "usb_c": "bool", "gan": "bool",
                       "color": "str"},
    "water bottles": {"capacity_oz": "int (use min)", "insulated": "bool", "material": "steel|plastic|glass",
                      "color": "str"},
}

DRAFT_SYSTEM = f"""Convert a shopping request into a purchase mandate. Output JSON only.

Categories and their attribute keys:
{json.dumps(ATTRIBUTE_SCHEMA, indent=1)}

Constraint format per attribute: {{"eq": value}} or {{"one_of": [..]}} or {{"min": n}} / {{"max": n}}.
Only include attributes the user actually asked for. Never invent a budget.

If anything required is missing or ambiguous (no budget, no category, a shoe request without size),
return {{"questions": ["..."]}} and nothing else.

Otherwise return:
{{"description": "<one-line restatement>", "category": "<category>", "required_attributes": {{...}},
  "quantity": <int>, "max_total_cents": <int, includes tax and shipping>}}"""


@dataclass
class DraftResult:
    draft: MandateDraft | None = None
    questions: list[str] = field(default_factory=list)
    error: str | None = None


class MandateDrafter:
    def __init__(self, llm: LLM, allowlist: tuple[str, ...] = DEFAULT_ALLOWLIST):
        self.llm = llm
        self.allowlist = allowlist

    def draft(self, request: str, answers: dict[str, str] | None = None) -> DraftResult:
        msg = request if not answers else request + "\n\nClarifications:\n" + "\n".join(
            f"Q: {q}\nA: {a}" for q, a in answers.items())
        turn = self.llm.step(DRAFT_SYSTEM, [{"role": "user", "content": msg}], [])
        m = re.search(r"\{.*\}", turn.text, re.S)
        if not m:
            return DraftResult(error="drafter returned no JSON")
        try:
            d = json.loads(m.group(0))
        except json.JSONDecodeError as e:
            return DraftResult(error=f"bad JSON: {e}")
        if d.get("questions"):
            return DraftResult(questions=[str(q) for q in d["questions"]])
        d.setdefault("merchant_allowlist", list(self.allowlist))
        try:
            draft = MandateDraft.model_validate(d)
        except ValidationError as e:
            return DraftResult(error=str(e))
        if draft.category not in ATTRIBUTE_SCHEMA:
            return DraftResult(questions=[f"I can shop for: {', '.join(ATTRIBUTE_SCHEMA)}. Which one did you mean?"])
        unknown = set(draft.required_attributes) - set(ATTRIBUTE_SCHEMA[draft.category])
        if unknown:
            return DraftResult(questions=[f"I can't filter {draft.category} by {', '.join(sorted(unknown))}. "
                                          "Drop it or rephrase?"])
        return DraftResult(draft=draft)
