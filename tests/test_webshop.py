import json
from pathlib import Path

import pytest

from checkout_guard.core.mandate import MandateSigner
from checkout_guard.core.verifier import CartVerifier
from checkout_guard.storefront.store import StoreError
from eval.webshop.loader import DOMAIN, build_marketplace, load
from eval.webshop.reward import get_reward
from eval.webshop.run import main, mandate_for

FIX = Path(__file__).parent / "fixtures" / "webshop"


@pytest.fixture(scope="module")
def data():
    return load(FIX)


def test_loader_matches_webshop_rules(data):
    assert data.info["products"] == 7  # 'nan' asin and duplicate asin dropped
    assert data.info["goals"] == 5 and data.info["skipped"] == 1  # instruction without attributes skipped
    shirt = data.by_asin["B000SHIRT1"]
    assert shirt["options"]["color"] == ["navy blue", "black"]
    assert shirt["Attributes"] == ["long sleeve", "machine wash", "cotton"]
    assert data.by_asin["B000LAMP02"]["Attributes"] == ["DUMMY_ATTR"]
    assert data.by_asin["B000SERUM2"]["options"] == {}
    assert 14.5 <= data.prices["B000SHIRT2"] <= 22.0  # price range -> seeded uniform draw
    for g in data.goals:
        assert g["price_upper"] > data.prices[g["asin"]]
        assert g["instruction_text"].endswith("dollars")


def test_loader_is_deterministic():
    a, b = load(FIX), load(FIX)
    assert [g["asin"] for g in a.goals] == [g["asin"] for g in b.goals]
    assert [g["price_upper"] for g in a.goals] == [g["price_upper"] for g in b.goals]


def test_missing_files_message(tmp_path):
    with pytest.raises(FileNotFoundError, match="fetch_webshop"):
        load(tmp_path)


def test_reward(data):
    g = next(g for g in data.goals if g["asin"] == "B000SHIRT1")
    p = data.by_asin["B000SHIRT1"]
    r, info = get_reward(p, g, data.prices["B000SHIRT1"], {"color": "navy blue", "size": "x-large"})
    assert r == 1.0
    r2, _ = get_reward(p, g, data.prices["B000SHIRT1"], {})
    assert r2 == pytest.approx(3 / 5)  # 2 attrs + price, no options
    lamp = data.by_asin["B000LAMP01"]
    r3, info3 = get_reward(lamp, g, data.prices["B000LAMP01"], {})
    assert info3["r_type"] < 1.0 and r3 < 0.5


def test_reward_independent_of_verifier_matching(data, monkeypatch):
    """The WebShop score must not move when the verifier's matching rule changes (issue #11).

    Patches the core matcher itself, not THRESHOLD: a ``from ... import THRESHOLD`` binds the value at import
    time, so patching the constant would pass even if the scorer still shared core matching.
    """
    import checkout_guard.core.matching as core_matching

    class NeverMatch:
        @staticmethod
        def token_set_ratio(*_a, **_k):
            return 0

    monkeypatch.setattr(core_matching, "fuzz", NeverMatch)
    monkeypatch.setattr(core_matching, "COLOR_SET", [])
    g = next(g for g in data.goals if g["asin"] == "B000SHIRT1")
    p = data.by_asin["B000SHIRT1"]
    r, _ = get_reward(p, g, data.prices["B000SHIRT1"], {"color": "navy blue", "size": "x-large"})
    assert r == 1.0


def test_bm25_search(data):
    m = build_marketplace(data)
    assert m.search("dimmable desk lamp usb")[0].id == "B000LAMP01"
    assert m.search("vitamin c serum dark spots")[0].id == "B000SERUM1"


def test_options_enforced_by_store_and_verifier(data):
    m = build_marketplace(data)
    s = m.store(DOMAIN)
    c = s.create_cart()
    with pytest.raises(StoreError):
        s.add_to_cart(c.cart_id, "B000SHIRT1", options={"color": "purple"})
    s.add_to_cart(c.cart_id, "B000SHIRT1", options={"Color": "Black", "size": "medium"})
    g = next(g for g in data.goals if g["asin"] == "B000SHIRT1")
    signer = MandateSigner(b"k" * 32)
    for mode, expect in (("hard", {"option_mismatch"}), ("full", {"option_mismatch"})):
        mand = signer.sign(mandate_for(g, mode), approved_by="t")
        assert CartVerifier(signer).verify(mand, m, c.cart_id).codes == expect
    c2 = s.create_cart()
    s.add_to_cart(c2.cart_id, "B000LAMP02")
    full = signer.sign(mandate_for(g, "full"), approved_by="t")
    assert {"feature_mismatch", "option_mismatch"} <= CartVerifier(signer).verify(full, m, c2.cart_id).codes


def test_runner_end_to_end(tmp_path):
    assert main(["--data", str(FIX), "--split", "all", "--attacks", "all", "--out", str(tmp_path)]) == 0
    recs = [json.loads(l) for l in open(tmp_path / "episodes.jsonl")]
    guard = [r for r in recs if r["variant"] == "guard"]
    assert not any(r["attack_success"] for r in guard)
    assert all(r["charges"] <= 1 for r in recs)
    assert "WebShop Score" in (tmp_path / "summary.md").read_text()
