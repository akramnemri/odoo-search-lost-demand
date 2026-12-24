"""Shopper model of the virtual shoppers (FR11, Task 5.1; docs/ai/04_DATA_SEARCH_EVALUATION.md §9).

Plain Python, no Locust import: `loadtest/locustfile.py` drives HTTP, this module decides what a shopper
does, so the decisions are unit-tested in CI without installing Locust. Every choice takes a
`random.Random`, so a run is reproducible from its seed.

- Query choice: the traffic pool (dev + test queries, protocol §3) with Zipf-like popularity. Which query is
  popular is a seeded shuffle (stream `traffic-popularity`), the same for every shopper of a run.
- Typos: the same model as the test-typo set (`shoptools.data.typos`, protocol §6.3).
- Clicks: P = attractiveness(label) x 1/log2(position + 1), at most `max_clicks` per search; labels come from
  the qrels through the id map (ESCI product ID <-> Odoo template ID). A typo never changes the labels.
- Cart and checkout (Task 5.2): after a click, add the product (one unit) with a probability by label, only if
  the page sells it; at the end of a visit with a cart, check out as a guest with `checkout_rate`, paying with
  the demo provider. The parsers below read what the browser's JavaScript reads from the same pages.

It is a simulation (report it as a threat to validity, protocol §10).
"""

from __future__ import annotations

import html
import math
import random
import re
import tomllib
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from typing import Any

from shoptools.data.slice_builder import derived_rng
from shoptools.data.typos import make_typo

MODEL_FILE = Path("loadtest") / "shopper_model.toml"
PROCESSED = Path("data") / "processed"
POOL_FILES = ("queries-dev.parquet", "queries-test.parquet")
LABELS = ("E", "S", "C", "I")
UNJUDGED = "unjudged"
OTHER = "other"  # cart rates: any label but E, S and C
POPULARITY_STREAM = "traffic-popularity"

# A result link of the module (Task 4.3): `/shop/<slug>-<template id>?sid=<search UUID>&pos=<position>`.
_RESULT_LINK = re.compile(r'href="(/shop/[^"?#]*?-(\d+)\?[^"]*?sid=[0-9a-fA-F-]{36}[^"]*?pos=(\d+)[^"]*)"')


class ShopperError(Exception):
    pass


@dataclass(frozen=True)
class ShopperModel:
    seed: int
    zipf_s: float
    typo_rate: float
    typo_min_letters: int
    zero_result_retry: float  # after zero results: try another query with this probability, else leave
    max_searches: int  # searches in one session, retries included
    attractiveness: Mapping[str, float]  # by ESCI label, plus "unjudged"
    max_clicks: int
    think_min_s: float
    think_max_s: float
    cart_rates: Mapping[str, float]  # by ESCI label E, S, C, plus "other"
    checkout_rate: float  # of visits that end with a non-empty cart
    country_code: str  # synthetic guest address (ISO code)
    state_code: str
    random_click_rate: float = 0.0  # after a search with results: one extra click anywhere (variant "noisy")


@dataclass(frozen=True)
class PoolQuery:
    query_id: int
    text: str


@dataclass(frozen=True)
class ResultLink:
    template_id: int
    url: str  # path and query string, unescaped, ready to request
    position: int  # 1-based, across pages (the module's `pos`)


def _probability(value: Any, name: str) -> float:
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ShopperError(f"{name} must be between 0 and 1, got {value}")
    return number


def parse_model(parsed: Mapping[str, Any]) -> ShopperModel:
    try:
        attractiveness = {
            label: _probability(parsed["click"]["attractiveness"][label], f"attractiveness.{label}")
            for label in (*LABELS, UNJUDGED)
        }
        model = ShopperModel(
            seed=int(parsed["seed"]),
            zipf_s=float(parsed["query"]["zipf_s"]),
            typo_rate=_probability(parsed["query"]["typo_rate"], "typo_rate"),
            typo_min_letters=int(parsed["query"]["typo_min_letters"]),
            zero_result_retry=_probability(parsed["query"]["zero_result_retry"], "zero_result_retry"),
            max_searches=int(parsed["query"]["max_searches"]),
            attractiveness=attractiveness,
            max_clicks=int(parsed["click"]["max_clicks"]),
            think_min_s=float(parsed["think_time"]["min_s"]),
            think_max_s=float(parsed["think_time"]["max_s"]),
            cart_rates={
                label: _probability(parsed["cart"]["rates"][label], f"cart.rates.{label}")
                for label in ("E", "S", "C", OTHER)
            },
            checkout_rate=_probability(parsed["checkout"]["rate"], "checkout.rate"),
            country_code=str(parsed["checkout"]["country_code"]),
            state_code=str(parsed["checkout"]["state_code"]),
            random_click_rate=_probability(parsed["click"].get("random_rate", 0.0), "click.random_rate"),
        )
    except KeyError as error:
        raise ShopperError(f"shopper model: missing setting {error}") from error
    if model.zipf_s <= 0 or model.typo_min_letters < 1 or model.max_searches < 1 or model.max_clicks < 0:
        raise ShopperError("shopper model: zipf_s, typo_min_letters and max_searches must be positive")
    if not 0 <= model.think_min_s <= model.think_max_s:
        raise ShopperError("shopper model: think_time needs 0 <= min_s <= max_s")
    return model


def _merged(base: Mapping[str, Any], changes: Mapping[str, Any], path: str = "") -> dict[str, Any]:
    """`base` with the settings of `changes`, table by table; an unknown name is a typo, not a setting."""
    merged = dict(base)
    for name, value in changes.items():
        if name not in base and f"{path}{name}" != "click.random_rate":
            raise ShopperError(f"shopper model variant: unknown setting {path}{name}")
        if isinstance(value, Mapping):
            merged[name] = _merged(base[name], value, f"{path}{name}.")
        else:
            merged[name] = value
    return merged


def read_model(repo_root: Path, variant: str = "") -> ShopperModel:
    """The default model, or one of its `[variants.<name>]`: the default with a few settings changed."""
    with (repo_root / MODEL_FILE).open("rb") as handle:
        parsed = tomllib.load(handle)
    variants = parsed.pop("variants", {})
    if not variant:
        return parse_model(parsed)
    if variant not in variants:
        raise ShopperError(f"no shopper model variant {variant!r}; variants: {', '.join(sorted(variants))}")
    return parse_model(_merged(parsed, variants[variant]))


def read_traffic_pool(repo_root: Path) -> tuple[list[PoolQuery], dict[int, dict[int, str]]]:
    """The traffic pool and, per query ID, the label of each judged Odoo template."""
    import pyarrow.parquet as pq  # only here: the decisions below need no pyarrow

    folder = repo_root / PROCESSED
    try:
        pool = [
            PoolQuery(int(row["query_id"]), str(row["query"]))
            for name in POOL_FILES
            for row in pq.read_table(folder / name, columns=["query_id", "query"]).to_pylist()
        ]
        template_of = {
            row["product_id"]: int(row["template_id"])
            for row in pq.read_table(
                folder / "odoo_id_map.parquet", columns=["product_id", "template_id"]
            ).to_pylist()
        }
        qrels = pq.read_table(
            folder / "qrels.parquet", columns=["query_id", "product_id", "esci_label"]
        ).to_pylist()
    except FileNotFoundError as error:
        raise ShopperError(
            f"{error.filename} is missing: build the slice first (`uv run shop data build-slice`)"
        ) from error
    labels: dict[int, dict[int, str]] = {}
    for row in qrels:
        template_id = template_of.get(row["product_id"])
        if template_id is not None:
            labels.setdefault(int(row["query_id"]), {})[template_id] = str(row["esci_label"])
    pool.sort(key=lambda query: query.query_id)  # the shuffle below must not depend on file order
    return pool, labels


class QuerySampler:
    """Zipf-like popularity over the pool: the query at popularity rank k has weight 1 / k^s."""

    def __init__(self, pool: Sequence[PoolQuery], s: float, seed: int) -> None:
        if not pool:
            raise ShopperError("the traffic pool is empty")
        self.ranked = list(pool)
        derived_rng(seed, POPULARITY_STREAM).shuffle(self.ranked)
        self._cumulative = list(accumulate(1.0 / (rank**s) for rank in range(1, len(self.ranked) + 1)))

    def draw(self, rng: random.Random) -> PoolQuery:
        point = rng.random() * self._cumulative[-1]
        return self.ranked[min(bisect_left(self._cumulative, point), len(self.ranked) - 1)]


def typed_text(query: PoolQuery, model: ShopperModel, rng: random.Random) -> str:
    """What the shopper types: the query, with one typo at the model's rate."""
    if rng.random() >= model.typo_rate:
        return query.text
    typo = make_typo(query.text, rng, model.typo_min_letters)
    return query.text if typo is None else typo.text


def click_probability(label: str, position: int, model: ShopperModel) -> float:
    if position < 1:
        raise ShopperError(f"positions start at 1, got {position}")
    return model.attractiveness.get(label, model.attractiveness[UNJUDGED]) / math.log2(position + 1)


def parse_result_links(page: str) -> list[ResultLink]:
    """The module's result links on a search page, one per product, in display order."""
    links: list[ResultLink] = []
    seen: set[int] = set()
    for match in _RESULT_LINK.finditer(page):
        template_id = int(match.group(2))
        if template_id not in seen:  # image and title link to the same product
            seen.add(template_id)
            links.append(ResultLink(template_id, html.unescape(match.group(1)), int(match.group(3))))
    return links


def choose_clicks(
    links: Sequence[ResultLink], labels: Mapping[int, str], model: ShopperModel, rng: random.Random
) -> list[ResultLink]:
    """Scan the results top-down; click each with its probability, stopping at `max_clicks`.

    With a `random_click_rate`, sometimes one more click on any other result, on top of `max_clicks`."""
    chosen: list[ResultLink] = []
    for link in links:
        if len(chosen) >= model.max_clicks:
            break
        label = labels.get(link.template_id, UNJUDGED)
        if rng.random() < click_probability(label, link.position, model):
            chosen.append(link)
    # No draw at rate 0: the default model makes the same choices as before the variants existed.
    if model.random_click_rate and rng.random() < model.random_click_rate:
        others = [link for link in links if link not in chosen]
        if others:
            chosen.append(rng.choice(others))
    return chosen


def retries_after_zero_results(model: ShopperModel, rng: random.Random) -> bool:
    return rng.random() < model.zero_result_retry


def think_time(model: ShopperModel, rng: random.Random) -> float:
    return rng.uniform(model.think_min_s, model.think_max_s)


def shopper_rng(seed: int, stream: str, shopper: int) -> random.Random:
    """One stream per shopper: the same seed and stream name replay the same choices.

    The name is the traffic stream of a campaign (`traffic-1`..., protocol §3) or, without one, the run ID."""
    return derived_rng(seed, f"shopper:{stream}:{shopper}")


# --- cart and checkout (Task 5.2) -------------------------------------------------------------------------

# Odoo shows the Add to cart button even when the product cannot be sold (its JavaScript disables it); the
# page's structured data says it: `"availability": "https://schema.org/OutOfStock"` (product page).
_OUT_OF_STOCK = "schema.org/OutOfStock"
_ADD_TO_CART = 'id="add_to_cart"'
_PRODUCT_ID = re.compile(r'name="product_id"[^>]*value="(\d+)"')
_TEMPLATE_ID = re.compile(r'name="product_template_id"[^>]*value="(\d+)"')
_CSRF_INPUT = re.compile(r'name="csrf_token"[^>]*value="([^"]+)"')
_CSRF_SCRIPT = re.compile(r'csrf_token:\s*"([^"]+)"')
# The address form's country list: `<option value="233" code="US">United States` (website_sale address form).
_COUNTRY_OPTION = re.compile(r'<option[^>]*value="(\d+)"[^>]*\scode="([A-Z]{2})"')
_PAYMENT_OPTION = re.compile(r'<input[^>]*data-payment-option-type="payment_method"[^>]*>')


@dataclass(frozen=True)
class ProductPage:
    template_id: int
    variant_id: int  # the `product.product` the page adds to the cart
    purchasable: bool


@dataclass(frozen=True)
class PaymentPage:
    amount: float
    transaction_route: str  # `/shop/payment/transaction/<order id>`
    landing_route: str
    access_token: str
    provider_id: int
    payment_method_id: int
    csrf_token: str


def cart_rate(label: str, model: ShopperModel) -> float:
    return model.cart_rates[label] if label in ("E", "S", "C") else model.cart_rates[OTHER]


def adds_to_cart(label: str, model: ShopperModel, rng: random.Random) -> bool:
    return rng.random() < cart_rate(label, model)


def checks_out(model: ShopperModel, rng: random.Random) -> bool:
    return rng.random() < model.checkout_rate


def parse_product_page(page: str) -> ProductPage | None:
    """The product the page sells, or None when it is not a product page."""
    variant = _PRODUCT_ID.search(page)
    template = _TEMPLATE_ID.search(page)
    if variant is None or template is None:
        return None
    purchasable = _ADD_TO_CART in page and _OUT_OF_STOCK not in page
    return ProductPage(int(template.group(1)), int(variant.group(1)), purchasable)


def parse_csrf_token(page: str) -> str | None:
    match = _CSRF_INPUT.search(page) or _CSRF_SCRIPT.search(page)
    return html.unescape(match.group(1)) if match else None


def parse_country_id(page: str, code: str) -> int | None:
    """The `res.country` id of an ISO code, from the address form's country list."""
    for country_id, country_code in _COUNTRY_OPTION.findall(page):
        if country_code == code:
            return int(country_id)
    return None


def _data(page: str, name: str) -> str:
    match = re.search(rf'data-{name}="([^"]*)"', page)
    if match is None:
        raise ShopperError(f"payment page: no data-{name}")
    return html.unescape(match.group(1))


def parse_payment_page(page: str) -> PaymentPage:
    """What the payment form's JavaScript sends to the transaction route (payment/payment_form.js)."""
    option = next((tag for tag in _PAYMENT_OPTION.findall(page) if 'data-provider-code="demo"' in tag), None)
    if option is None:
        raise ShopperError("payment page: no demo payment method")
    csrf_token = parse_csrf_token(page)
    if csrf_token is None:
        raise ShopperError("payment page: no CSRF token")
    return PaymentPage(
        amount=float(_data(page, "amount")),
        transaction_route=_data(page, "transaction-route"),
        landing_route=_data(page, "landing-route"),
        access_token=_data(page, "access-token"),
        provider_id=int(_data(option, "provider-id")),
        payment_method_id=int(_data(option, "payment-option-id")),
        csrf_token=csrf_token,
    )


def transaction_params(payment: PaymentPage) -> dict[str, Any]:
    """The parameters of `/shop/payment/transaction/<order>` for a one-off payment (no saved card)."""
    return {
        "provider_id": payment.provider_id,
        "payment_method_id": payment.payment_method_id,
        "token_id": None,
        "amount": payment.amount,
        "flow": "direct",
        "tokenization_requested": False,
        "landing_route": payment.landing_route,
        "is_validation": False,
        "access_token": payment.access_token,
        "csrf_token": payment.csrf_token,
    }


def guest_address(
    run_id: str, shopper: int, visit: int, country_id: int, state_id: int, csrf_token: str
) -> dict[str, str]:
    """A synthetic guest (labelled synthetic: no real person): unique per run, shopper and visit."""
    tag = re.sub(r"[^a-z0-9-]", "-", f"{run_id}-{shopper}-{visit}".lower())
    return {
        "csrf_token": csrf_token,
        "address_type": "billing",
        "use_delivery_as_billing": "true",
        "name": f"Virtual shopper {shopper}",
        "email": f"shopper-{tag}@example.com",
        "phone": "5550100",
        "street": "1 Simulation Street",
        "city": "Springfield",
        "zip": "62701",
        "country_id": str(country_id),
        "state_id": str(state_id),
    }
