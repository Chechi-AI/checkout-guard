"""WebShop's own matching rule, frozen for scoring (issue #11).

Ported from princeton-nlp/WebShop (MIT License): ``web_agent_site/engine/normalize.py`` (colour list,
``normalize_color``) and the ``fuzz.token_set_ratio(...) > 85`` rule in ``web_agent_site/engine/goal.py``.

This module is the scorer's copy. It deliberately imports nothing from ``checkout_guard`` so that tuning
the verifier's matching can never move the WebShop Score used to judge the verifier.
"""
from __future__ import annotations

from rapidfuzz import fuzz, utils

THRESHOLD = 85

COLOR_SET = [
    'alabaster', 'apricot', 'aqua', 'ash', 'asphalt', 'azure', 'banana', 'beige', 'black', 'blue', 'blush',
    'bordeaux', 'bronze', 'brown', 'burgundy', 'camel', 'camo', 'caramel', 'champagne', 'charcoal', 'cheetah',
    'chestnut', 'chocolate', 'christmas', 'coffee', 'cognac', 'copper', 'coral', 'cranberry', 'cream',
    'crystal', 'dark', 'denim', 'eggplant', 'elephant', 'espresso', 'fuchsia', 'gold', 'granite', 'grape',
    'graphite', 'grass', 'gray', 'green', 'grey', 'heather', 'indigo', 'ivory', 'ivy', 'khaki', 'lavender',
    'lemon', 'leopard', 'light', 'lilac', 'lime', 'magenta', 'maroon', 'mauve', 'merlot', 'midnight', 'mint',
    'mocha', 'multicolor', 'mushroom', 'mustard', 'natural', 'navy', 'nude', 'olive', 'orange', 'peach',
    'pewter', 'pink', 'plum', 'purple', 'rainbow', 'red', 'rose', 'royal', 'rust', 'sand', 'sapphire',
    'seashell', 'silver', 'skull', 'slate', 'steel', 'stone', 'stonewash', 'sunflower', 'tan', 'taupe', 'teal',
    'tiger', 'turquoise', 'violet', 'walnut', 'wheat', 'white', 'wine', 'yellow'
]


def normalize_color(color_string: str) -> str:
    for norm_color in COLOR_SET:
        if norm_color in color_string:
            return norm_color
    return color_string


_NON_ASCII = {i: None for i in range(128, 256)}  # thefuzz utils.asciidammit (force_ascii=True)


def _full_process(s: str) -> str:
    return utils.default_process(s.translate(_NON_ASCII))


def token_set(a: str, b: str) -> int:
    """thefuzz ``fuzz.token_set_ratio`` with its defaults (``force_ascii`` and ``full_process``) and integer
    rounding."""
    return int(round(fuzz.token_set_ratio(_full_process(a), _full_process(b))))
