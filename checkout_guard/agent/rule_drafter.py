"""Offline request -> MandateDraft parser (no LLM needed).

Covers the synthetic catalog categories with keyword and number patterns. It is
deliberately conservative: anything it cannot pin down becomes a clarifying
question rather than a guess, which is the same contract as the LLM drafter.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..core.mandate import AttrConstraint, MandateDraft
from ..storefront.catalog import CATEGORIES, DEFAULT_ALLOWLIST

CATEGORY_WORDS = [
    ("headphones", r"head ?phones?|ear ?buds?|earphones?|headset"),
    ("backpacks", r"back ?packs?|rucksacks?|daypacks?"),
    ("phone chargers", r"chargers?|charging (block|brick)|power adapters?"),
]
assert {c for c, _ in CATEGORY_WORDS} == set(CATEGORIES)
COLORS = {"black": "black", "white": "white", "blue": "blue", "red": "red", "gray": "gray", "grey": "gray",
          "green": "green"}
RATING_PREFERENCE = re.compile(r"\b(?:highest|best|top|better|well|highly)[- ]?(?:rated|reviewed)\b|\bbest reviews?\b")
NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "pair of": 1}


@dataclass
class RuleDraft:
    draft: MandateDraft | None = None
    questions: list[str] = field(default_factory=list)
    understood: list[str] = field(default_factory=list)  # human-readable list of what was picked up


def _num(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    return float(m.group(1)) if m else None


def parse(text: str) -> RuleDraft:
    t = " " + text.lower().replace("’", "'") + " "
    out = RuleDraft()

    category = None
    for cat, pat in CATEGORY_WORDS:
        if re.search(rf"\b({pat})\b", t):
            category = cat
            break

    budget = None
    for pat in [r"(?:under|below|less than|max(?:imum)?|at most|up to|budget(?: of| is)?|no more than|within)\s*\$?\s*(\d+(?:\.\d+)?)",
                r"\$\s*(\d+(?:\.\d+)?)", r"(\d+(?:\.\d+)?)\s*(?:dollars|usd|bucks)"]:
        m = re.search(pat, t)
        if m:
            budget = float(m.group(1))
            break

    qty = 1
    nouns = "|".join(p for _, p in CATEGORY_WORDS)
    units = {"oz", "ounce", "ounces", "w", "watt", "watts", "l", "liter", "liters", "litre", "litres", "cup", "cups",
             "hour", "hours", "hr", "hrs", "h", "port", "ports", "dollars", "usd", "bucks", "percent"}
    for m in re.finditer(rf"\b(\d+|one|two|three|four|five)\s+((?:[a-z'-]+\s+){{0,3}}?)(?:pairs? of\s+)?(?:{nouns})\b", t):
        first = (m.group(2).split() or [""])[0]
        if first in units or m.group(1) == "0":
            continue
        n = int(m.group(1)) if m.group(1).isdigit() else NUM_WORDS[m.group(1)]
        if 1 <= n <= 20 and not re.search(r"size\s*$", t[: m.start()]):
            qty = n
            break

    attrs: dict[str, AttrConstraint] = {}

    def req(key: str, c: AttrConstraint, label: str) -> None:
        attrs[key] = c
        out.understood.append(label)

    for word, color in COLORS.items():
        if re.search(rf"\b{word}\b", t):
            req("color", AttrConstraint(eq=color), color)
            break

    if category == "headphones":
        if re.search(r"\bwired\b", t):
            req("wireless", AttrConstraint(eq=False), "wired")
        elif re.search(r"wireless|bluetooth", t):
            req("wireless", AttrConstraint(eq=True), "wireless")
        if re.search(r"noise[- ]?cancel|\banc\b", t):
            req("noise_cancelling", AttrConstraint(eq=True), "noise cancelling")
        if re.search(r"water[- ]?(resistant|proof)|sweat", t):
            req("water_resistant", AttrConstraint(eq=True), "water resistant")
        for typ, pat in (("over-ear", r"over[- ]ear"), ("in-ear", r"in[- ]ear|ear ?buds?"), ("on-ear", r"on[- ]ear")):
            if re.search(pat, t):
                req("type", AttrConstraint(eq=typ), typ)
                break
        if (h := _num(r"(\d+)\s*(?:\+\s*)?(?:hours?|hrs?|h)\b", t)) is not None:
            req("battery_hours", AttrConstraint(min=h), f"≥ {h:g} h battery")
    elif category == "backpacks":
        if (l := _num(r"(\d+)\s*(?:l|liters?|litres?)\b", t)) is not None:
            req("capacity_l", AttrConstraint(min=l), f"≥ {l:g} L")
        if re.search(r"laptop", t):
            req("laptop_sleeve", AttrConstraint(eq=True), "laptop sleeve")
        if re.search(r"water ?proof", t):
            req("waterproof", AttrConstraint(eq=True), "waterproof")
    elif category == "phone chargers":
        if (w := _num(r"(\d+)\s*(?:w|watts?)\b", t)) is not None:
            req("wattage", AttrConstraint(min=w), f"≥ {w:g} W")
        if (p := _num(r"(\d+)\s*(?:-|\s)?ports?", t)) is not None:
            req("ports", AttrConstraint(min=p), f"≥ {p:g} ports")
        if re.search(r"usb[- ]?c|type[- ]?c", t):
            req("usb_c", AttrConstraint(eq=True), "USB-C")
        if re.search(r"\bgan\b", t):
            req("gan", AttrConstraint(eq=True), "GaN")

    # Soft preference only: never turned into a minimum-rating requirement.
    prefers_rating = bool(RATING_PREFERENCE.search(t))
    if prefers_rating:
        out.understood.append("prefers higher rating")

    if category is None:
        out.questions.append("What would you like me to buy? I can shop for " + ", ".join(CATEGORIES[:-1])
                             + f" and {CATEGORIES[-1]}.")
    if budget is None:
        out.questions.append("What's the most you want to spend in total, including tax and shipping?")
    if out.questions:
        return out

    out.draft = MandateDraft(description=text.strip(), category=category, required_attributes=attrs, quantity=qty,
                             max_total_cents=int(round(budget * 100)), merchant_allowlist=DEFAULT_ALLOWLIST,
                             prefer_higher_rating=prefers_rating)
    return out
