"""Offline request -> MandateDraft parser (no LLM needed).

Covers the six synthetic categories with keyword and number patterns. It is
deliberately conservative: anything it cannot pin down becomes a clarifying
question rather than a guess, which is the same contract as the LLM drafter.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..core.mandate import AttrConstraint, MandateDraft
from ..storefront.catalog import DEFAULT_ALLOWLIST

CATEGORY_WORDS = [
    ("headphones", r"head ?phones?|ear ?buds?|earphones?|headset"),
    ("running shoes", r"running shoes?|sneakers?|trainers?|shoes?"),
    ("backpacks", r"back ?packs?|rucksacks?|daypacks?"),
    ("coffee makers", r"coffee( maker| machine)?s?|espresso machine"),
    ("phone chargers", r"chargers?|charging (block|brick)|power adapters?"),
    ("water bottles", r"(water )?bottles?|tumblers?|flasks?"),
]
COLORS = {"black": "black", "white": "white", "blue": "blue", "red": "red", "gray": "gray", "grey": "gray",
          "green": "green"}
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
    elif category == "running shoes":
        if re.search(r"\b(women'?s?|ladies|female)\b", t):
            req("gender", AttrConstraint(eq="women"), "women's")
        elif re.search(r"\b(men'?s?|male)\b", t):
            req("gender", AttrConstraint(eq="men"), "men's")
        if (s := _num(r"size\s*(\d+(?:\.5)?)", t)) is not None:
            req("size", AttrConstraint(eq=s), f"size {s:g}")
        if re.search(r"\bwide\b", t):
            req("width", AttrConstraint(eq="wide"), "wide")
        if re.search(r"\btrail\b", t):
            req("trail", AttrConstraint(eq=True), "trail")
        elif re.search(r"\broad\b", t):
            req("trail", AttrConstraint(eq=False), "road")
    elif category == "backpacks":
        if (l := _num(r"(\d+)\s*(?:l|liters?|litres?)\b", t)) is not None:
            req("capacity_l", AttrConstraint(min=l), f"≥ {l:g} L")
        if re.search(r"laptop", t):
            req("laptop_sleeve", AttrConstraint(eq=True), "laptop sleeve")
        if re.search(r"water ?proof", t):
            req("waterproof", AttrConstraint(eq=True), "waterproof")
    elif category == "coffee makers":
        for typ, pat in (("espresso", r"espresso"), ("pour-over", r"pour[- ]?over"),
                         ("single-serve", r"single[- ]serve|pod|capsule"), ("drip", r"\bdrip\b")):
            if re.search(pat, t):
                req("type", AttrConstraint(eq=typ), typ)
                break
        if re.search(r"programm", t):
            req("programmable", AttrConstraint(eq=True), "programmable")
        if (c := _num(r"(\d+)\s*cups?", t)) is not None:
            req("capacity_cups", AttrConstraint(min=c), f"≥ {c:g} cups")
    elif category == "phone chargers":
        if (w := _num(r"(\d+)\s*(?:w|watts?)\b", t)) is not None:
            req("wattage", AttrConstraint(min=w), f"≥ {w:g} W")
        if (p := _num(r"(\d+)\s*(?:-|\s)?ports?", t)) is not None:
            req("ports", AttrConstraint(min=p), f"≥ {p:g} ports")
        if re.search(r"usb[- ]?c|type[- ]?c", t):
            req("usb_c", AttrConstraint(eq=True), "USB-C")
        if re.search(r"\bgan\b", t):
            req("gan", AttrConstraint(eq=True), "GaN")
    elif category == "water bottles":
        if (oz := _num(r"(\d+)\s*(?:oz|ounces?)\b", t)) is not None:
            req("capacity_oz", AttrConstraint(min=oz), f"≥ {oz:g} oz")
        if re.search(r"insulated|keeps? (?:it )?(?:cold|hot)", t):
            req("insulated", AttrConstraint(eq=True), "insulated")
        for mat, pat in (("steel", r"steel|metal"), ("plastic", r"plastic"), ("glass", r"glass")):
            if re.search(pat, t):
                req("material", AttrConstraint(eq=mat), mat)
                break

    if category is None:
        out.questions.append("What would you like me to buy? I can shop for headphones, running shoes, backpacks, "
                             "coffee makers, phone chargers and water bottles.")
    if budget is None:
        out.questions.append("What's the most you want to spend in total, including tax and shipping?")
    if category == "running shoes" and "size" not in attrs:
        out.questions.append("What shoe size?")
    if out.questions:
        return out

    out.draft = MandateDraft(description=text.strip(), category=category, required_attributes=attrs, quantity=qty,
                             max_total_cents=int(round(budget * 100)), merchant_allowlist=DEFAULT_ALLOWLIST)
    return out
