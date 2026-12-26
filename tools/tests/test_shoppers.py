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


# --- cart and checkout (Task 5.2) -------------------------------------------------------------------------


def test_cart_and_checkout_defaults(model: shoppers.ShopperModel) -> None:
    # docs/ai/04_DATA_SEARCH_EVALUATION.md §9
    assert dict(model.cart_rates) == {"E": 0.35, "S": 0.15, "C": 0.10, "other": 0.02}
    assert model.checkout_rate == 0.4
    assert (model.country_code, model.state_code) == ("US", "IL")


def test_cart_rate_by_label(model: shoppers.ShopperModel) -> None:
    assert shoppers.cart_rate("E", model) == 0.35
    assert shoppers.cart_rate("C", model) == 0.10
    assert shoppers.cart_rate("I", model) == 0.02
    assert shoppers.cart_rate("unjudged", model) == 0.02


def test_add_to_cart_and_checkout_rates(model: shoppers.ShopperModel) -> None:
    rng = random.Random(21)
    added = sum(shoppers.adds_to_cart("E", model, rng) for _ in range(20_000)) / 20_000
    checked_out = sum(shoppers.checks_out(model, rng) for _ in range(20_000)) / 20_000
    assert added == pytest.approx(0.35, abs=0.01)
    assert checked_out == pytest.approx(0.4, abs=0.01)


_PRODUCT = (
    '<script type="application/ld+json">{"offers": {"availability": "https://schema.org/{stock}"}}</script>'
    '<input type="hidden" class="product_template_id" name="product_template_id" value="4224"/>'
    '<input type="hidden" class="product_id" name="product_id" value="4230"/>'
    '<a id="add_to_cart" role="button" href="#">Add to cart</a>'
)


def test_parse_product_page() -> None:
    page = _PRODUCT.replace("{stock}", "InStock")
    assert shoppers.parse_product_page(page) == shoppers.ProductPage(4224, 4230, True)


def test_out_of_stock_product_is_not_purchasable() -> None:
    page = shoppers.parse_product_page(_PRODUCT.replace("{stock}", "OutOfStock"))
    assert page is not None and not page.purchasable


def test_not_a_product_page() -> None:
    assert shoppers.parse_product_page("<html>Search results for</html>") is None


def test_parse_csrf_token_from_a_form_or_the_page_script() -> None:
    assert shoppers.parse_csrf_token('<input type="hidden" name="csrf_token" value="abc&amp;1"/>') == "abc&1"
    assert shoppers.parse_csrf_token('odoo.__session_info__ = {csrf_token: "tok123o"}') == "tok123o"
    assert shoppers.parse_csrf_token("<html></html>") is None


def test_parse_country_id() -> None:
    page = (
        '<option value="232" code="UY">Uruguay</option><option value="233" code="US">United States</option>'
    )
    assert shoppers.parse_country_id(page, "US") == 233
    assert shoppers.parse_country_id(page, "FR") is None


_PAYMENT = (
    '<form id="o_payment_form" data-amount="19.99" data-currency-id="1" data-partner-id="146"'
    ' data-transaction-route="/shop/payment/transaction/291" data-landing-route="/shop/payment/validate"'
    ' data-access-token="d9ace607-2d55">'
    '<input name="o_payment_radio" type="radio" data-payment-option-type="payment_method"'
    ' id="o_payment_method_231" checked="True" data-payment-option-id="231" data-payment-method-code="demo"'
    ' data-provider-id="6" data-provider-code="demo" data-provider-state="test"/>'
    '</form><script>odoo.__session_info__ = {csrf_token: "tok"}</script>'
)


def test_parse_payment_page_and_transaction_params() -> None:
    payment = shoppers.parse_payment_page(_PAYMENT)
    assert payment == shoppers.PaymentPage(
        19.99, "/shop/payment/transaction/291", "/shop/payment/validate", "d9ace607-2d55", 6, 231, "tok"
    )
    params = shoppers.transaction_params(payment)
    # The keys payment/payment_form.js `_prepareTransactionRouteParams` sends (Odoo 19.0).
    assert set(params) == {
        "provider_id",
        "payment_method_id",
        "token_id",
        "amount",
        "flow",
        "tokenization_requested",
        "landing_route",
        "is_validation",
        "access_token",
        "csrf_token",
    }
    assert (params["flow"], params["token_id"], params["tokenization_requested"]) == ("direct", None, False)


def test_payment_page_without_the_demo_provider_is_an_error() -> None:
    with pytest.raises(shoppers.ShopperError, match="demo"):
        shoppers.parse_payment_page(
            _PAYMENT.replace('data-provider-code="demo"', 'data-provider-code="stripe"')
        )


def test_guest_address_is_synthetic_and_unique() -> None:
    first = shoppers.guest_address("Locust-20261215T2109Z", 3, 1, 233, 22, "tok")
    other = shoppers.guest_address("Locust-20261215T2109Z", 3, 2, 233, 22, "tok")
    assert first["email"] == "shopper-locust-20261215t2109z-3-1@example.com"
    assert first["email"] != other["email"]
    assert first["email"].endswith("@example.com")  # reserved domain: never a real person
    assert (first["country_id"], first["state_id"], first["csrf_token"]) == ("233", "22", "tok")
    assert {"name", "email", "street", "city", "zip"} <= set(first)


def test_noisy_variant_changes_only_the_clicks(model: shoppers.ShopperModel) -> None:
    noisy = shoppers.read_model(REPO_ROOT, "noisy")  # protocol §5.3, campaign D6
    assert noisy.attractiveness == {"E": 0.4, "S": 0.25, "C": 0.15, "I": 0.10, "unjudged": 0.10}
    assert (model.random_click_rate, noisy.random_click_rate) == (0.0, 0.05)
    same = replace(noisy, attractiveness=model.attractiveness, random_click_rate=0.0)
    assert same == model


def test_unknown_variant_or_setting_is_refused(tmp_path: Path) -> None:
    with pytest.raises(shoppers.ShopperError, match="no shopper model variant 'calm'; variants: noisy"):
        shoppers.read_model(REPO_ROOT, "calm")
    text = (REPO_ROOT / shoppers.MODEL_FILE).read_text(encoding="utf-8")
    (tmp_path / "loadtest").mkdir()
    (tmp_path / shoppers.MODEL_FILE).write_text(
        text + "\n[variants.typing.query]\ntypo_rat = 0.5\n", encoding="utf-8"
    )
    with pytest.raises(shoppers.ShopperError, match="unknown setting query.typo_rat"):
        shoppers.read_model(tmp_path, "typing")


def test_random_clicks_come_on_top_and_never_repeat(model: shoppers.ShopperModel) -> None:
    nobody = dict.fromkeys(model.attractiveness, 0.0)
    noisy = replace(model, attractiveness=nobody, random_click_rate=0.05)
    rng = random.Random(7)
    clicks = [shoppers.choose_clicks(_links(10), {}, noisy, rng) for _ in range(20_000)]
    assert sum(map(len, clicks)) / len(clicks) == pytest.approx(0.05, abs=0.005)
    assert {chosen[0].position for chosen in clicks if chosen} == set(range(1, 11))  # anywhere on the page
    always = replace(noisy, random_click_rate=1.0)
    everyone = replace(always, attractiveness=dict.fromkeys(model.attractiveness, 1.0))
    chosen = shoppers.choose_clicks(_links(10), {}, everyone, rng)
    assert len(chosen) >= everyone.max_clicks and len({link.template_id for link in chosen}) == len(chosen)
    assert shoppers.choose_clicks([], {}, always, rng) == []


def test_default_model_draws_nothing_for_random_clicks(model: shoppers.ShopperModel) -> None:
    rng, expected = random.Random(3), random.Random(3)
    nobody = replace(model, attractiveness=dict.fromkeys(model.attractiveness, 0.0))
    shoppers.choose_clicks(_links(4), {}, nobody, rng)
    for _ in range(4):
        expected.random()  # one draw per result, none more
    assert rng.random() == expected.random()
