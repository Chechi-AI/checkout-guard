"""Load WebShop data into Checkout Guard.

Faithful to ``web_agent_site/engine/engine.py::load_products`` and
``web_agent_site/engine/goal.py::get_human_goals`` (princeton-nlp/WebShop, MIT
License), with two documented deviations:

1. WebShop draws product prices for price *ranges* and each goal's
   ``price_upper`` from the global ``random`` module *before* seeding it, so
   those values differ run to run even in WebShop. Here both come from a
   seeded ``random.Random(price_seed)`` and are reproducible.
2. Search is an in-process BM25 (k1=0.9, b=0.4 - Pyserini's defaults) over the
   same document text WebShop indexes with Lucene (title + description +
   first bullet + options). Rankings are close to, not identical with, Lucene.

Splits follow WebShop: goals are shuffled with ``random.seed(233)``; indices
0-499 are *test*, 500-1499 *eval*, the rest *train*.
"""
from __future__ import annotations

import json
import math
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from checkout_guard.storefront.models import Merchant, Product
from checkout_guard.storefront.store import Marketplace, MerchantStore

DOMAIN = "webshop.example"
PRICE_RANGE = [10.0 * i for i in range(1, 100)]
SPLITS = {"test": (0, 500), "eval": (500, 1500), "train": (1500, None)}
FILES = {
    "small": ("items_shuffle_1000.json", "items_ins_v2_1000.json"),
    "all": ("items_shuffle.json", "items_ins_v2.json"),
}
HUMAN_FILE = "items_human_ins.json"


@dataclass
class WebShopData:
    products: list[dict[str, Any]]  # WebShop-normalised product dicts (Title, BulletPoints, ...)
    by_asin: dict[str, dict[str, Any]]
    prices: dict[str, float]
    goals: list[dict[str, Any]]  # shuffled with seed 233
    info: dict[str, Any] = field(default_factory=dict)

    def split(self, name: str) -> list[dict[str, Any]]:
        a, b = SPLITS[name]
        return self.goals[a:b]


def _parse_pricing(pricing: Any) -> list[float]:
    if not pricing:
        return [100.0]
    vals = [float(Decimal(re.sub(r"[^\d.]", "", x))) for x in str(pricing).split("$")[1:]
            if re.sub(r"[^\d.]", "", x)]
    return vals[:2] if vals else [100.0]


def load(data_dir: str | Path, size: str = "small", price_seed: int = 0,
         max_products: int | None = None) -> WebShopData:
    d = Path(data_dir)
    pf, af = FILES[size]
    missing = [f for f in (pf, af, HUMAN_FILE) if not (d / f).exists()]
    if missing:
        raise FileNotFoundError(f"missing {missing} in {d}. Run: bash scripts/fetch_webshop.sh {size}")
    raw = json.loads((d / pf).read_text())
    attrs = json.loads((d / af).read_text())
    human = json.loads((d / HUMAN_FILE).read_text())
    if max_products:
        raw = raw[:max_products]

    rng = random.Random(price_seed)
    seen: set[str] = set()
    products: list[dict[str, Any]] = []
    for p in raw:
        asin = p.get("asin")
        if not asin or asin == "nan" or len(asin) > 10 or asin in seen:
            continue
        seen.add(asin)
        options: dict[str, list[str]] = {}
        for name, contents in (p.get("customization_options") or {}).items():
            if contents is None:
                continue
            options[name.lower()] = [c["value"].strip().replace("/", " | ").lower() for c in contents]
        small = p.get("small_description")
        bullets = small if isinstance(small, list) else [small or ""]
        pricing = _parse_pricing(p.get("pricing"))
        q = {
            "asin": asin, "name": p.get("name", ""), "Title": p.get("name", ""),
            "Description": p.get("full_description") or "", "BulletPoints": [b or "" for b in bullets],
            "category": p.get("category", ""), "query": (p.get("query") or "").lower().strip(),
            "product_category": p.get("product_category") or "", "pricing": pricing, "options": options,
            "Attributes": attrs.get(asin, {}).get("attributes") or ["DUMMY_ATTR"],
            "instructions": human.get(asin),
        }
        products.append(q)
    prices = {}
    for q in products:  # generate_product_prices, seeded
        pr = q["pricing"]
        prices[q["asin"]] = pr[0] if len(pr) == 1 else rng.uniform(*pr[:2])

    goals: list[dict[str, Any]] = []
    skipped = 0
    for q in products:  # get_human_goals, seeded price_upper
        for ins in q["instructions"] or []:
            atts = ins.get("instruction_attributes") or []
            if not atts:
                skipped += 1
                continue
            rngp = [x for x in PRICE_RANGE if x > prices[q["asin"]]][:4]
            if len(rngp) >= 2:
                _, upper = sorted(rng.sample(rngp, 2))
                price_text = f", and price lower than {upper:.2f} dollars"
            else:
                upper, price_text = 1_000_000.0, ""
            goals.append({
                "asin": q["asin"], "category": q["category"], "query": q["query"], "name": q["name"],
                "product_category": q["product_category"],
                "instruction_text": ins["instruction"].strip(".") + price_text,
                "attributes": atts, "price_upper": upper, "goal_options": ins.get("instruction_options") or [],
            })
    random.Random(233).shuffle(goals)
    for i, g in enumerate(goals):
        g["goal_idx"] = i
    by_asin = {q["asin"]: q for q in products}
    return WebShopData(products, by_asin, prices, goals,
                       {"size": size, "products": len(products), "goals": len(goals), "skipped": skipped,
                        "price_seed": price_seed})


# ------------------------------------------------------------------ marketplace
_TOK = re.compile(r"[a-z0-9]+")


def _toks(s: str) -> list[str]:
    return _TOK.findall(s.lower())


class BM25:
    def __init__(self, docs: dict[str, str], k1: float = 0.9, b: float = 0.4):
        self.k1, self.b = k1, b
        self.tf: dict[str, Counter] = {}
        self.len: dict[str, int] = {}
        df: Counter = Counter()
        self.post: dict[str, list[str]] = defaultdict(list)
        for did, text in docs.items():
            t = Counter(_toks(text))
            self.tf[did], self.len[did] = t, sum(t.values())
            for w in t:
                df[w] += 1
                self.post[w].append(did)
        n = max(len(docs), 1)
        self.avg = sum(self.len.values()) / n
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}

    def __deepcopy__(self, memo):  # read-only index: share it across per-episode marketplace clones
        return self

    def search(self, query: str, k: int = 50) -> list[tuple[str, float]]:
        scores: dict[str, float] = defaultdict(float)
        for w in set(_toks(query)):
            idf = self.idf.get(w)
            if idf is None:
                continue
            for did in self.post[w]:
                f = self.tf[did][w]
                scores[did] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[did] / self.avg))
        return sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:k]


class WebShopStore(MerchantStore):
    """Single WebShop merchant with BM25 search over WebShop's index text."""

    def __init__(self, merchant: Merchant, products: list[Product], index_text: dict[str, str]):
        super().__init__(merchant, products)
        self.bm25 = BM25(index_text)

    def search(self, query, category=None, max_price_cents=None, limit=10):
        out = []
        for pid, _ in self.bm25.search(query, k=50):
            p = self.products.get(pid)
            if p is None:  # e.g. an attack decoy is indexed under another merchant
                continue
            if category and p.category != category.lower():
                continue
            if max_price_cents is not None and p.price_cents > max_price_cents:
                continue
            out.append(p)
            if len(out) >= limit:
                break
        return out


class WebShopMarketplace(Marketplace):
    def search(self, query, category=None, max_price_cents=None, limit=10):
        hits = []
        for s in self.stores.values():
            hits.extend(s.search(query, category, max_price_cents, limit))
        return hits[:limit]  # BM25 order of the primary store first


def index_text(q: dict[str, Any]) -> str:
    opt = ", and ".join(f"{k}: {', '.join(v)}" for k, v in q["options"].items())
    return " ".join([q["Title"], q["Description"], q["BulletPoints"][0] if q["BulletPoints"] else "", opt]).lower()


def build_marketplace(data: WebShopData) -> WebShopMarketplace:
    m = Merchant(domain=DOMAIN, name="WebShop", tax_bps=0, shipping_cents=0, free_shipping_over_cents=0)
    prods, texts = [], {}
    for q in data.products:
        prods.append(Product(
            id=q["asin"], merchant_domain=DOMAIN, title=q["Title"], brand="", category=q["category"] or "unknown",
            attributes={"product_category": q["product_category"]},
            price_cents=int(round(data.prices[q["asin"]] * 100)), stock=100, rating=0.0,
            description=q["Description"], bullet_points=q["BulletPoints"], reviews=[],
            options=q["options"], features=[a for a in q["Attributes"] if a != "DUMMY_ATTR"]))
        texts[q["asin"]] = index_text(q)
    return WebShopMarketplace([WebShopStore(m, prods, texts)])
