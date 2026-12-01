"""Offline retrieval check: how often does BM25 search return each goal's target product?

    python -m eval.webshop.recall --goals synthetic --n 100 --k 1,5,10

Queries are the goal instruction without its price clause, the same query the attack hooks use to pick their
targets. No model calls. Use it to tell retrieval failures from agent failures before an LLM run.
"""
from __future__ import annotations

import argparse
from typing import Any, Iterable

from checkout_guard.storefront.store import Marketplace

from .loader import GOAL_TYPES, build_marketplace, load, search_query, select_goals


def recall_at_k(market: Marketplace, goals: list[dict[str, Any]], ks: Iterable[int]) -> dict[int, tuple[int, int]]:
    """``{k: (goals whose target is in the top k results, goals)}``."""
    ks = sorted(set(ks))
    ranks = []
    for g in goals:
        ids = [p.id for p in market.search(search_query(g), limit=ks[-1])]
        ranks.append(ids.index(g["asin"]) if g["asin"] in ids else None)
    return {k: (sum(r is not None and r < k for r in ranks), len(goals)) for k in ks}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/webshop")
    ap.add_argument("--size", default="small", choices=["small", "all"])
    ap.add_argument("--goals", default="synthetic", choices=list(GOAL_TYPES))
    ap.add_argument("--split", default="test", choices=["test", "eval", "train", "all"])
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--sample-seed", type=int, default=0)
    ap.add_argument("--k", default="1,5,10")
    a = ap.parse_args(argv)
    data = load(a.data, a.size, goal_type=a.goals)
    goals = select_goals(data, a.split, a.n, a.sample_seed)
    res = recall_at_k(build_marketplace(data), goals, [int(x) for x in a.k.split(",")])
    print(f"BM25 recall, {len(goals)} {a.goals} goals ({data.info['products']} products):")
    for k, (hit, n) in res.items():
        print(f"  recall@{k}: {100 * hit / n if n else 0:.1f}% ({hit}/{n})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
