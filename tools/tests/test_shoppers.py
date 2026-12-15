"""Shopper model of the virtual shoppers (Task 5.1): seeded, hand-checked where a number is asserted."""

from __future__ import annotations

import math
import random
import tomllib
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from shoptools import shoppers
from shoptools.data.typos import make_typo
from shoptools.shoppers import PoolQuery, ResultLink

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def model() -> shoppers.ShopperModel:
    return shoppers.read_model(REPO_ROOT)


def _pool(size: int) -> list[PoolQuery]:
    return [PoolQuery(query_id, f"query number {query_id}") for query_id in range(1, size + 1)]


def test_model_file_has_the_documented_defaults(model: shoppers.ShopperModel) -> None:
    # docs/ai/04_DATA_SEARCH_EVALUATION.md §9
    assert model.seed == 20261025
    assert (model.zipf_s, model.typo_rate, model.typo_min_letters) == (1.1, 0.15, 4)
    assert model.zero_result_retry == 0.3
    assert dict(model.attractiveness) == {"E": 0.6, "S": 0.25, "C": 0.1, "I": 0.03, "unjudged": 0.03}
    assert model.max_clicks == 2
    assert (model.think_min_s, model.think_max_s) == (2, 8)


def test_model_rejects_a_probability_above_one() -> None:
    parsed = tomllib.loads((REPO_ROOT / shoppers.MODEL_FILE).read_text(encoding="utf-8"))
    parsed["query"]["typo_rate"] = 1.5
    with pytest.raises(shoppers.ShopperError, match="typo_rate"):
        shoppers.parse_model(parsed)


def test_model_reports_a_missing_setting() -> None:
    parsed = tomllib.loads((REPO_ROOT / shoppers.MODEL_FILE).read_text(encoding="utf-8"))
    del parsed["click"]["max_clicks"]
    with pytest.raises(shoppers.ShopperError, match="max_clicks"):
        shoppers.parse_model(parsed)


def test_sampler_follows_zipf_weights(model: shoppers.ShopperModel) -> None:
    sampler = shoppers.QuerySampler(_pool(50), model.zipf_s, model.seed)
    rng = random.Random(7)
    draws = Counter(sampler.draw(rng).query_id for _ in range(40_000))
    total = sum(1 / rank**model.zipf_s for rank in range(1, 51))
    for rank in (1, 2, 10):
        expected = (1 / rank**model.zipf_s) / total
        observed = draws[sampler.ranked[rank - 1].query_id] / 40_000
        assert observed == pytest.approx(expected, abs=0.01)


def test_sampler_popularity_order_is_seeded_and_independent_of_input_order(
    model: shoppers.ShopperModel,
) -> None:
    pool = _pool(30)
    first = shoppers.QuerySampler(pool, model.zipf_s, model.seed).ranked
    again = shoppers.QuerySampler(pool, model.zipf_s, model.seed).ranked
    other_seed = shoppers.QuerySampler(pool, model.zipf_s, model.seed + 1).ranked
    assert first == again
    assert first != other_seed
    assert first != pool  # shuffled: popularity is not the query ID order


def test_sampler_rejects_an_empty_pool(model: shoppers.ShopperModel) -> None:
    with pytest.raises(shoppers.ShopperError, match="empty"):
        shoppers.QuerySampler([], model.zipf_s, model.seed)


def test_typo_rate_and_typo_model(model: shoppers.ShopperModel) -> None:
    query = PoolQuery(1, "wireless headphones for running")
    rng = random.Random(11)
    typed = [shoppers.typed_text(query, model, rng) for _ in range(20_000)]
    changed = sum(text != query.text for text in typed) / len(typed)
    assert changed == pytest.approx(model.typo_rate, abs=0.01)
    for text in typed:
        assert len(text.split()) == len(query.text.split())  # one edit in one word, never a new word


def test_typed_text_uses_the_test_typo_model(model: shoppers.ShopperModel) -> None:
    always = replace(model, typo_rate=1.0)
    query = PoolQuery(1, "running shoes")
    rng, reference = random.Random(3), random.Random(3)
    reference.random()  # the rate draw comes first
    expected = make_typo(query.text, reference, model.typo_min_letters)
    assert expected is not None
    assert shoppers.typed_text(query, always, rng) == expected.text


def test_query_without_an_eligible_word_stays_unchanged(model: shoppers.ShopperModel) -> None:
    always = replace(model, typo_rate=1.0)
    assert shoppers.typed_text(PoolQuery(1, "a b 12"), always, random.Random(1)) == "a b 12"


def test_click_probability_by_label_and_position(model: shoppers.ShopperModel) -> None:
    assert shoppers.click_probability("E", 1, model) == pytest.approx(0.6)  # log2(2) = 1
    assert shoppers.click_probability("E", 3, model) == pytest.approx(0.3)  # log2(4) = 2
    assert shoppers.click_probability("S", 7, model) == pytest.approx(0.25 / 3)  # log2(8) = 3
    assert shoppers.click_probability("unjudged", 1, model) == pytest.approx(0.03)
    assert shoppers.click_probability("X", 2, model) == pytest.approx(0.03 / math.log2(3))
    with pytest.raises(shoppers.ShopperError):
        shoppers.click_probability("E", 0, model)


def _links(count: int) -> list[ResultLink]:
    return [
        ResultLink(100 + position, f"/shop/p-{100 + position}?sid=x&pos={position}", position)
        for position in range(1, count + 1)
    ]


def test_clicks_never_exceed_the_maximum(model: shoppers.ShopperModel) -> None:
    eager = replace(model, attractiveness={label: 1.0 for label in model.attractiveness})
    links = _links(10)
    rng = random.Random(5)
    for _ in range(200):
        assert len(shoppers.choose_clicks(links, {}, eager, rng)) <= model.max_clicks
    # With probability 1 at position 1, the first click is always the top result.
    assert shoppers.choose_clicks(links, {}, eager, rng)[0].position == 1


def test_clicks_follow_the_labels(model: shoppers.ShopperModel) -> None:
    links = _links(1)
    rng = random.Random(9)
    exact = sum(bool(shoppers.choose_clicks(links, {101: "E"}, model, rng)) for _ in range(20_000)) / 20_000
    irrelevant = (
        sum(bool(shoppers.choose_clicks(links, {101: "I"}, model, rng)) for _ in range(20_000)) / 20_000
    )
    assert exact == pytest.approx(0.6, abs=0.015)
    assert irrelevant == pytest.approx(0.03, abs=0.005)


def test_parse_result_links_reads_the_module_links() -> None:
    sid = "c52f9749-70f1-4e93-af9a-3d54bcadbe76"
    page = (
        '<div id="o_wsale_products_grid">'
        f'<a href="/shop/b00t71gyui-nike-shoe-4224?sid={sid}&amp;pos=1"><img/></a>'
        f'<a href="/shop/b00t71gyui-nike-shoe-4224?sid={sid}&amp;pos=1">Nike</a>'
        f'<a href="/shop/b00t71gvbu-other-shoe-4223?sid={sid}&amp;pos=2">Other</a>'
        '<a href="/shop/category/shoes-3">Shoes</a>'
        '<a href="/shop/plain-product-12">no search link</a>'
        "</div>"
    )
    assert shoppers.parse_result_links(page) == [
        ResultLink(4224, f"/shop/b00t71gyui-nike-shoe-4224?sid={sid}&pos=1", 1),
        ResultLink(4223, f"/shop/b00t71gvbu-other-shoe-4223?sid={sid}&pos=2", 2),
    ]


def test_zero_result_retry_rate(model: shoppers.ShopperModel) -> None:
    rng = random.Random(13)
    rate = sum(shoppers.retries_after_zero_results(model, rng) for _ in range(20_000)) / 20_000
    assert rate == pytest.approx(0.3, abs=0.01)


def test_think_time_stays_in_range(model: shoppers.ShopperModel) -> None:
    rng = random.Random(17)
    assert all(2 <= shoppers.think_time(model, rng) <= 8 for _ in range(1_000))


def test_shopper_streams_are_reproducible_and_distinct() -> None:
    first = [shoppers.shopper_rng(1, "run-a", 1).random() for _ in range(2)]
    assert first[0] == first[1]
    assert shoppers.shopper_rng(1, "run-a", 1).random() != shoppers.shopper_rng(1, "run-a", 2).random()
    assert shoppers.shopper_rng(1, "run-a", 1).random() != shoppers.shopper_rng(1, "run-b", 1).random()


def test_traffic_pool_from_the_slice() -> None:
    if not (REPO_ROOT / shoppers.PROCESSED / "qrels.parquet").exists():
        pytest.skip("data/processed is not built on this machine (CI)")
    pool, labels = shoppers.read_traffic_pool(REPO_ROOT)
    assert len(pool) == 1_000  # dev 300 + test 700 (protocol §3)
    assert len({query.query_id for query in pool}) == 1_000
    assert all(query.query_id in labels for query in pool)  # every pool query has judged products in the shop
    assert {label for judged in labels.values() for label in judged.values()} <= set(shoppers.LABELS)
