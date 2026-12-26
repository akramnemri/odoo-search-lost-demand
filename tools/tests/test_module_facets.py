"""Host tests of services/facets.py (Task 9.2): the counts asked for and how they are read."""

from __future__ import annotations

from typing import Any

import pytest

from services.facets import (
    BRAND,
    PRICE,
    STOCK,
    Facets,
    PriceRange,
    Selection,
    Value,
    read_facets,
    with_facets,
)
from services.query_builder import ES_TUNED_STOCK, MalformedResponse, SearchFilters, build_search

BODY = build_search(ES_TUNED_STOCK, "red lamp", SearchFilters(website_id=1), 1000)
CHOSEN = Selection(brand="acme", price_min=10, price_max=24.99, in_stock_only=True)


def limits(body: dict[str, Any], group: str) -> list[dict[str, Any]]:
    return body["aggs"][group]["filter"]["bool"]["filter"]


def test_without_a_choice_the_search_itself_is_unchanged() -> None:
    body = with_facets(BODY, Selection())
    assert "post_filter" not in body
    assert {key: value for key, value in body.items() if key != "aggs"} == BODY


def test_choices_filter_the_hits_after_the_counts() -> None:
    body = with_facets(BODY, CHOSEN)
    assert body["query"] == BODY["query"]
    assert body["post_filter"]["bool"]["filter"] == [
        {"term": {"brand.kw": "acme"}},
        {"range": {"price": {"gte": 10, "lte": 24.99}}},
        {"term": {"in_stock": True}},
    ]


def test_each_count_ignores_its_own_choice_only() -> None:
    body = with_facets(BODY, CHOSEN)
    assert {"term": {"brand.kw": "acme"}} not in limits(body, BRAND)
    assert len(limits(body, BRAND)) == 2
    assert {"term": {"brand.kw": "acme"}} in limits(body, PRICE)
    assert {"term": {"in_stock": True}} not in limits(body, STOCK)


def test_price_ranges_follow_each_other_without_a_gap() -> None:
    ranges = with_facets(BODY, Selection())["aggs"][PRICE]["aggs"]["values"]["range"]["ranges"]
    assert ranges[0] == {"from": 0.0, "to": 10.0}
    assert ranges[-1] == {"from": 100.0}
    assert all(before["to"] == after["from"] for before, after in zip(ranges, ranges[1:], strict=False))


def test_reading_the_counts() -> None:
    name = {"hits": {"hits": [{"_source": {"brand": "Acme"}}]}}
    response = {
        "aggregations": {
            "brand": {"values": {"buckets": [{"key": "acme", "doc_count": 4, "name": name}]}},
            "category": {"values": {"buckets": [{"key": 7, "doc_count": 5}]}},
            "price": {
                "values": {
                    "buckets": [
                        {"from": 0.0, "to": 10.0, "doc_count": 1},
                        {"from": 10.0, "to": 25.0, "doc_count": 0},
                        {"from": 100.0, "doc_count": 3},
                    ]
                }
            },
            "stock": {"values": {"doc_count": 6}},
        }
    }
    assert read_facets(response) == Facets(
        brands=(Value("acme", "Acme", 4),),
        categories=(Value("7", "", 5),),
        prices=(PriceRange(0.0, 9.99, 1), PriceRange(100.0, 0.0, 3)),
        in_stock=6,
    )


def test_a_wrong_answer_is_refused() -> None:
    with pytest.raises(MalformedResponse):
        read_facets({"hits": {"hits": []}})
