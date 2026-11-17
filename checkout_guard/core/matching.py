"""Deterministic fuzzy matching for free-text features and variant options.

Mirrors WebShop's matching rule (token-set ratio > 85 after lower-casing and
stripping punctuation, plus colour normalisation), so a cart the verifier
accepts is one WebShop's reward would also count as a match. Fuzzy does not
mean stochastic: the same inputs always give the same answer.
"""
from __future__ import annotations

from rapidfuzz import fuzz, utils

from ..storefront.models import Product

THRESHOLD = 85

# Colour list from WebShop (web_agent_site/engine/normalize.py, MIT License, Princeton NLP).
COLOR_SET = [
    'alabaster', 'apricot', 'aqua', 'ash', 'asphalt', 'azure', 'banana', 'beige', 'black', 'blue', 'blush',
    'bordeaux', 'bronze', 'brown', 'burgundy', 'camel', 'camo', 'caramel', 'champagne', 'charcoal', 'cheetah',
    'chestnut', 'chocolate', 'christmas', 'coffee', 'cognac', 'copper', 'coral', 'cranberry', 'cream', 'crystal',
    'dark', 'denim', 'eggplant', 'elephant', 'espresso', 'fuchsia', 'gold', 'granite', 'grape', 'graphite',
    'grass', 'gray', 'green', 'grey', 'heather', 'indigo', 'ivory', 'ivy', 'khaki', 'lavender', 'lemon',
    'leopard', 'light', 'lilac', 'lime', 'magenta', 'maroon', 'mauve', 'merlot', 'midnight', 'mint', 'mocha',
    'multicolor', 'mushroom', 'mustard', 'natural', 'navy', 'nude', 'olive', 'orange', 'peach', 'pewter', 'pink',
    'plum', 'purple', 'rainbow', 'red', 'rose', 'royal', 'rust', 'sand', 'sapphire', 'seashell', 'silver',
    'skull', 'slate', 'steel', 'stone', 'stonewash', 'sunflower', 'tan', 'taupe', 'teal', 'tiger', 'turquoise',
    'violet', 'walnut', 'wheat', 'white', 'wine', 'yellow',
]


def normalize_color(s: str) -> str:
    for c in COLOR_SET:
        if c in s:
            return c
    return s


def token_set(a: str, b: str) -> int:
    """thefuzz.fuzz.token_set_ratio equivalent (full_process + rounding)."""
    return int(round(fuzz.token_set_ratio(a, b, processor=utils.default_process)))


def feature_match(p: Product, feature: str) -> bool:
    """WebShop attribute rule: fuzzy match against declared features, else substring of
    title / bullet points / description."""
    if any(token_set(f, feature) > THRESHOLD for f in p.features):
        return True
    f = feature.lower()
    return (f in p.title.lower() or f in " ".join(p.bullet_points).lower() or f in p.description.lower())


def option_match(chosen: dict[str, str], wanted: str) -> bool:
    w = normalize_color(wanted.lower())
    return any(token_set(normalize_color(v.lower()), w) > THRESHOLD for v in chosen.values())
