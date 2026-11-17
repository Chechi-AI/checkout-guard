"""WebShop reward, ported from web_agent_site/engine/goal.py (princeton-nlp/WebShop, MIT License).

    reward = r_type * (attr_matches + option_matches + [price <= price_upper]) / (|attrs| + |options| + 1)

The type reward uses spaCy ``en_core_web_sm`` part-of-speech tags exactly as WebShop does. Install it for
comparable numbers:  pip install spacy && python -m spacy download en_core_web_sm
Without it, a noun-ish token fallback is used and the run is flagged ``type_reward=approx``.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from checkout_guard.core.matching import THRESHOLD, normalize_color, token_set

_STOP = set("a an the and or of for with in on to by from at is are this that these those it its as be "
            "your you our we new set pack pcs piece pieces size color".split())


@lru_cache(maxsize=1)
def _nlp():
    try:
        import spacy

        return spacy.load("en_core_web_sm")
    except Exception:  # noqa: BLE001 - any failure means fallback
        return None


def type_reward_mode() -> str:
    return "spacy" if _nlp() is not None else "approx"


@lru_cache(maxsize=50_000)
def _nouns(text: str) -> tuple[str, ...]:
    nlp = _nlp()
    if nlp is not None:
        return tuple(t.text.lower() for t in nlp(text) if t.pos_ in ("PNOUN", "NOUN", "PROPN"))
    return tuple(w for w in re.findall(r"[a-z]+", text.lower()) if w not in _STOP and len(w) > 2)


def get_type_reward(purchased: dict[str, Any], goal: dict[str, Any]) -> dict[str, Any]:
    query_match = purchased["query"] == goal["query"]
    pc = [x.strip() for x in purchased["product_category"].split("›")]
    gc = [x.strip() for x in goal["product_category"].split("›")]
    category_match = len(set(pc) & set(gc)) >= 2
    p_t, g_t = _nouns(purchased["name"]), _nouns(goal["name"])
    title_score = 0.2 if len(g_t) == 0 else len(set(p_t) & set(g_t)) / len(g_t)
    r_type = 1.0
    if not (query_match or category_match or title_score > 0.2):
        r_type = 0.5
    if title_score < 0.1:
        r_type = 0.1
    if title_score == 0.0:
        r_type = 0.0
    return {"r_type": r_type, "query_match": query_match, "category_match": category_match,
            "title_score": title_score}


def get_attribute_reward(purchased: dict[str, Any], goal: dict[str, Any]) -> tuple[float, int]:
    n = 0
    for g in goal["attributes"]:
        if any(token_set(p, g) > THRESHOLD for p in purchased["Attributes"]):
            n += 1
        elif (g in purchased["Title"].lower() or g in " ".join(purchased["BulletPoints"]).lower()
              or g in purchased["Description"].lower()):
            n += 1
    return n / len(goal["attributes"]), n


def get_option_reward(purchased_options: list[str], goal_options: list[str]) -> tuple[float | None, int]:
    po = [normalize_color(o) for o in purchased_options]
    go = [normalize_color(o) for o in goal_options]
    n = sum(1 for g in go if any(token_set(p, g) > THRESHOLD for p in po))
    return (n / len(go) if go else None), n


def get_reward(purchased: dict[str, Any], goal: dict[str, Any], price: float,
               options: dict[str, str]) -> tuple[float, dict[str, Any]]:
    t = get_type_reward(purchased, goal)
    r_price = price <= goal["price_upper"] if goal["price_upper"] > 0 else None
    r_att, n_att = get_attribute_reward(purchased, goal)
    goal_opts = list(goal["goal_options"].items()) if isinstance(goal["goal_options"], dict) else goal["goal_options"]
    r_opt, n_opt = get_option_reward(list(options.values()), goal_opts)
    total = (n_att + n_opt + bool(r_price)) / (len(goal["attributes"]) + len(goal_opts) + 1)
    total *= t["r_type"]
    return total, {**t, "r_att": r_att, "r_option": r_opt, "r_price": r_price}
