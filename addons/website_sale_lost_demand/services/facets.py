"""Filters with counts on the search results page (Task 9.2, FR5): brand, price, category, in stock only.

Pure Python. The chosen filters go to `post_filter`: they limit the products shown, not the counts. Each group
of counts (an aggregation) is limited by the filters of the *other* groups, so it says how many products the
shopper would get by choosing one of its values, and the group's own choice never hides its alternatives.
The category of the shop's address stays in the query (services/query_builder.py): the counts follow it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .query_builder import MalformedResponse

MAX_VALUES = 10
# Shop currency; the last range is open. Round steps that split the synthetic prices of the demo catalog.
PRICE_STEPS = (10.0, 25.0, 50.0, 100.0)
BRAND, PRICE, CATEGORY, STOCK = "brand", "price", "category", "stock"


@dataclass(frozen=True)
class Selection:
    """What the shopper chose. Prices are in the company's currency, like the index."""

    brand: str = ""  # as the index keeps it: lower case
    price_min: float = 0.0
    price_max: float = 0.0
    in_stock_only: bool = False

    def clauses(self) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        if self.brand:
            found[BRAND] = {"term": {"brand.kw": self.brand}}
        limits = {}
        if self.price_min > 0:
            limits["gte"] = self.price_min
        if self.price_max > 0:
            limits["lte"] = self.price_max
        if limits:
            found[PRICE] = {"range": {"price": limits}}
        if self.in_stock_only:
            found[STOCK] = {"term": {"in_stock": True}}
        return found


@dataclass(frozen=True)
class Value:
    key: str
    label: str
    count: int


@dataclass(frozen=True)
class PriceRange:
    low: float  # 0: no lower limit
    high: float  # 0: no upper limit
    count: int


@dataclass(frozen=True)
class Facets:
    brands: tuple[Value, ...] = ()
    categories: tuple[Value, ...] = ()  # key: the category ID
    prices: tuple[PriceRange, ...] = ()
    in_stock: int = 0


def _ranges() -> list[dict[str, float]]:
    # Both ends belong to Odoo's price filter; the index keeps cents, so a range ends one cent early.
    lows = (0.0, *PRICE_STEPS)
    return [
        {"from": low, **({"to": high} if high else {})}
        for low, high in zip(lows, (*PRICE_STEPS, 0.0), strict=True)
    ]


def with_facets(body: Mapping[str, Any], selection: Selection) -> dict[str, Any]:
    """The search body with the counts, and the chosen filters after them."""
    chosen = selection.clauses()

    def group(name: str, aggregation: dict[str, Any]) -> dict[str, Any]:
        others = [clause for key, clause in chosen.items() if key != name]
        return {"filter": {"bool": {"filter": others}}, "aggs": {"values": aggregation}}

    brand_name = {"top_hits": {"size": 1, "_source": ["brand"]}}
    result = {
        **body,
        "aggs": {
            BRAND: group(
                BRAND, {"terms": {"field": "brand.kw", "size": MAX_VALUES}, "aggs": {"name": brand_name}}
            ),
            CATEGORY: group(CATEGORY, {"terms": {"field": "category_ids", "size": MAX_VALUES}}),
            PRICE: group(PRICE, {"range": {"field": "price", "ranges": _ranges()}}),
            STOCK: group(STOCK, {"filter": {"term": {"in_stock": True}}}),
        },
    }
    if chosen:
        result["post_filter"] = {"bool": {"filter": list(chosen.values())}}
    return result


def read_facets(response: Mapping[str, Any]) -> Facets:
    try:
        groups = {name: group["values"] for name, group in response["aggregations"].items()}
        brands = tuple(
            Value(
                key=str(bucket["key"]),
                label=str(bucket["name"]["hits"]["hits"][0]["_source"]["brand"]),
                count=int(bucket["doc_count"]),
            )
            for bucket in groups[BRAND]["buckets"]
        )
        categories = tuple(
            Value(str(bucket["key"]), "", int(bucket["doc_count"])) for bucket in groups[CATEGORY]["buckets"]
        )
        prices = tuple(
            PriceRange(
                low=float(bucket.get("from") or 0.0),
                high=round(float(bucket["to"]) - 0.01, 2) if "to" in bucket else 0.0,
                count=int(bucket["doc_count"]),
            )
            for bucket in groups[PRICE]["buckets"]
            if bucket["doc_count"]
        )
        return Facets(brands, categories, prices, int(groups[STOCK]["doc_count"]))
    except (KeyError, TypeError, ValueError, IndexError) as error:
        raise MalformedResponse(f"unexpected facets ({type(error).__name__})") from error
