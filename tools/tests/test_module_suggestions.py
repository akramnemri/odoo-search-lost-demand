"""Host tests of services/suggestions.py (Task 9.1): what is kept, what is asked, how the answer is read."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from services import suggestions
from services.query_builder import MalformedResponse, SearchFilters
from services.suggestions import (
    MIN_SESSIONS,
    SUGGESTIONS,
    popular_request,
    read_suggestions,
    refresh,
    suggest_request,
    suggestion_documents,
)

NOW = datetime(2027, 1, 2, 11, 0, 0, tzinfo=UTC)


def bucket(query: str, searches: int, sessions: int) -> dict[str, Any]:
    return {"key": query, "doc_count": searches, "sessions": {"value": sessions}}


def answer(*buckets: dict[str, Any]) -> dict[str, Any]:
    return {"aggregations": {"queries": {"buckets": list(buckets)}}}


def test_only_searches_of_several_shoppers_are_kept() -> None:
    documents = suggestion_documents(
        answer(
            bucket("red lamp", 9, 4),
            bucket("my own secret", 20, MIN_SESSIONS - 1),  # one or two people, however often
            bucket("lamp for <email>", 5, 5),
            bucket("a search that is really far too long", 5, 5),
        ),
        NOW,
    )
    assert documents == [
        {"query": "red lamp", "searches": 9, "sessions": 4, "refreshed_at": "2027-01-02T11:00:00Z"}
    ]


def test_only_successful_shopper_searches_are_read() -> None:
    filters = popular_request(NOW)["query"]["bool"]["filter"]
    assert {"range": {"search.result_count": {"gte": 1}}} in filters
    assert {"terms": {"traffic": ["human", "virtual"]}} in filters
    assert {"range": {"@timestamp": {"gte": "2026-12-03T11:00:00Z"}}} in filters
    engines = next(f["terms"]["search.engine"] for f in filters if "search.engine" in f.get("terms", {}))
    assert "odoo_fallback" not in engines


class FakeClient:
    def __init__(self, exists: bool, response: dict[str, Any]) -> None:
        self.calls: list[str] = []
        self.exists, self.response = exists, response
        self.indices = self
        self.operations: list[dict[str, Any]] = []
        self.deleted: dict[str, Any] = {}

    def search(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(f"search {index}")
        return self.response

    def create(self, index: str, settings: dict[str, Any], mappings: dict[str, Any]) -> None:
        self.calls.append(f"create {index}")

    def bulk(self, operations: list[dict[str, Any]], refresh: bool) -> dict[str, Any]:
        self.calls.append("bulk")
        self.operations = operations
        return {"errors": False}

    def delete_by_query(self, index: str, query: dict[str, Any], conflicts: str, refresh: bool) -> None:
        self.calls.append(f"delete {index}")
        self.deleted = query


class Indices:
    def __init__(self, client: FakeClient, found: bool) -> None:
        self.client, self.found = client, found

    def exists(self, index: str) -> bool:
        return self.found

    def create(self, **values: Any) -> None:
        self.client.create(**values)


@pytest.mark.parametrize("found", [True, False])
def test_refresh_writes_the_new_ones_before_it_deletes_the_old_ones(found: bool) -> None:
    client = FakeClient(found, answer(bucket("red lamp", 9, 4)))
    client.indices = Indices(client, found)

    assert refresh(client, NOW) == 1

    created = [] if found else [f"create {SUGGESTIONS}"]
    assert client.calls == ["search shop-events", *created, "bulk", f"delete {SUGGESTIONS}"]
    assert client.operations[0] == {"index": {"_index": SUGGESTIONS, "_id": "red lamp"}}
    assert client.deleted == {"range": {"refreshed_at": {"lt": "2027-01-02T11:00:00Z"}}}


def test_products_are_asked_with_the_shoppers_filters() -> None:
    lines = suggest_request("shop-products", "red la", SearchFilters(website_id=1), 2)
    assert lines[0] == {"index": SUGGESTIONS, "ignore_unavailable": True}
    assert lines[1]["size"] == 2
    assert {"term": {"published": True}} in lines[3]["query"]["bool"]["filter"]


def hits(*rows: tuple[int, bool]) -> dict[str, Any]:
    found = [{"_id": str(number), "fields": {"in_stock": [stock]}} for number, stock in rows]
    return {"hits": {"total": {"value": 40}, "hits": found}}


def test_in_stock_products_first_and_the_typed_text_is_no_suggestion() -> None:
    popular = {"hits": {"hits": [{"_source": {"query": "red lamp"}}, {"_source": {"query": "red lamps"}}]}}
    found = read_suggestions({"responses": [popular, hits((7, False), (8, True), (9, True))]}, "Red lamp")
    assert found.queries == ("red lamps",)
    assert found.product_ids == (8, 9, 7)
    assert found.product_count == 40


def test_no_suggestion_index_yet_still_gives_products() -> None:
    found = read_suggestions({"responses": [{"hits": {"hits": []}}, hits((8, True))]}, "red")
    assert (found.queries, found.product_ids) == ((), (8,))


def test_an_error_of_the_product_search_is_not_an_empty_answer() -> None:
    with pytest.raises(MalformedResponse):
        read_suggestions({"responses": [{"hits": {"hits": []}}, {"error": {}, "status": 400}]}, "red")


def test_words_as_typed_come_before_words_that_look_alike() -> None:
    """ "headph" is headphones; "health" is one typo away and must never come first."""
    lines = suggestions.suggest_request("shop-products", "headph", SearchFilters(website_id=1), 2)

    popular = lines[1]
    typed, typo = popular["query"]["dis_max"]["queries"]
    assert typed["constant_score"]["filter"]["multi_match"]["type"] == "bool_prefix"
    assert typo["constant_score"]["filter"]["match"]["query"]["fuzziness"] == "AUTO:4,8"
    assert typed["constant_score"]["boost"] > typo["constant_score"]["boost"]
    assert popular["sort"][0] == "_score"  # the number of sessions only decides between equals
    products = lines[3]["query"]["bool"]["must"][0]["bool"]["should"]
    assert products[0]["constant_score"]["boost"] == suggestions.AS_TYPED
