"""Search-bar suggestions (Task 9.1, FR4): popular searches and product names while the shopper types.

Pure Python, no `odoo` import. Two parts:

- `refresh()` rebuilds the small index `shop-suggestions` from the event stream: the searches of the last 30
  days that returned products. A search is kept only when at least `MIN_SESSIONS` different sessions made it:
  what one person typed is never shown to another. Every document carries the time of its refresh; those of
  earlier refreshes are then deleted, so a word nobody searches any more disappears.
- `suggest()` asks for both kinds in one request (`_msearch`), inside the search bar's own time limit.

Typos: the words are matched as typed so far (`bool_prefix`) or, for a word that is complete but misspelt,
with the same tolerance as the shop search (fuzziness AUTO, first letter kept). Typo matches come last.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .lost_demand import COUNTED_TRAFFIC, SOURCE
from .query_builder import ES_ENGINES, MalformedResponse, SearchFilters, shopper_filters

SUGGESTIONS = "shop-suggestions"
EVENTS = "shop-events"
WINDOW_DAYS = 30
MIN_SESSIONS = 3
MAX_QUERIES = 2000
MAX_WORDS = 6  # longer searches are too particular to suggest
CANDIDATES = 30  # products asked for: Odoo's own rules may remove some before the few are shown
MIN_LETTERS = 2
# Two typos from 8 letters on (AUTO: from 6): a half-typed "headph" must not suggest searches for "head".
POPULAR_FUZZINESS = "AUTO:4,8"
AS_TYPED = 1000  # added to the score of the words as typed: above any relevance score of a typo match

SETTINGS = {"number_of_shards": 1, "number_of_replicas": 0}
MAPPINGS = {
    "dynamic": "strict",
    "properties": {
        "query": {"type": "search_as_you_type"},
        "searches": {"type": "integer"},
        "sessions": {"type": "integer"},
        "refreshed_at": {"type": "date"},
    },
}


@dataclass(frozen=True)
class Suggestions:
    queries: tuple[str, ...]
    product_ids: tuple[int, ...]
    product_count: int  # every matching product, for the "All results" link


def _body(response: Any) -> Mapping[str, Any]:
    body = getattr(response, "body", response)
    return body if isinstance(body, Mapping) else {}


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- the refresh job ----------------------------------------------------------------------------------------


def popular_request(now: datetime) -> dict[str, Any]:
    """Searches answered by Elasticsearch with at least one product; the first page only counts."""
    return {
        "size": 0,
        "track_total_hits": False,
        "query": {
            "bool": {
                "filter": [
                    {"term": {"source": SOURCE}},
                    {"terms": {"traffic": list(COUNTED_TRAFFIC)}},
                    {"term": {"event.type": "search"}},
                    {"term": {"search.page": 1}},
                    {"range": {"search.result_count": {"gte": 1}}},
                    {"terms": {"search.engine": list(ES_ENGINES)}},
                    {"range": {"@timestamp": {"gte": _iso(now - timedelta(days=WINDOW_DAYS))}}},
                ]
            }
        },
        "aggs": {
            "queries": {
                "terms": {
                    "field": "search.query_normalized",
                    "size": MAX_QUERIES,
                    "min_doc_count": MIN_SESSIONS,
                },
                "aggs": {"sessions": {"cardinality": {"field": "session.id"}}},
            }
        },
    }


def suggestion_documents(response: Mapping[str, Any], now: datetime) -> list[dict[str, Any]]:
    try:
        buckets = response["aggregations"]["queries"]["buckets"]
    except (KeyError, TypeError) as error:
        raise MalformedResponse(f"unexpected aggregation answer ({type(error).__name__})") from error
    documents = []
    for bucket in buckets:
        query, sessions = str(bucket["key"]), int(bucket["sessions"]["value"])
        # "<email>", "<phone>": text the capture masked (services/events.py).
        if sessions < MIN_SESSIONS or "<" in query or len(query.split()) > MAX_WORDS:
            continue
        documents.append(
            {
                "query": query,
                "searches": int(bucket["doc_count"]),
                "sessions": sessions,
                "refreshed_at": _iso(now),
            }
        )
    return documents


def refresh(client: Any, now: datetime) -> int:
    """Rebuild the suggestions from the events; the number kept. Client errors go to the caller."""
    documents = suggestion_documents(_body(client.search(index=EVENTS, body=popular_request(now))), now)
    if not client.indices.exists(index=SUGGESTIONS):
        client.indices.create(index=SUGGESTIONS, settings=SETTINGS, mappings=MAPPINGS)
    if documents:
        operations: list[dict[str, Any]] = []
        for document in documents:
            operations += [{"index": {"_index": SUGGESTIONS, "_id": document["query"]}}, document]
        if _body(client.bulk(operations=operations, refresh=True)).get("errors"):
            raise MalformedResponse("Elasticsearch refused some suggestions")
    client.delete_by_query(
        index=SUGGESTIONS,
        query={"range": {"refreshed_at": {"lt": _iso(now)}}},
        conflicts="proceed",
        refresh=True,
    )
    return len(documents)


# --- the search bar -----------------------------------------------------------------------------------------


def _typed(text: str, field: str, words_field: str, fuzziness: str = "AUTO") -> dict[str, dict[str, Any]]:
    """Two ways to match: the words as typed so far, and complete words with a typo."""
    return {
        "typed": {
            "multi_match": {
                "query": text,
                "type": "bool_prefix",
                "operator": "and",
                "fields": [field, f"{field}._2gram", f"{field}._3gram"],
            }
        },
        "typo": {
            "match": {
                words_field: {"query": text, "operator": "and", "fuzziness": fuzziness, "prefix_length": 1}
            }
        },
    }


def _first(query: dict[str, Any], boost: int) -> dict[str, Any]:
    return {"constant_score": {"filter": query, "boost": boost}}


def _popular_query(text: str) -> dict[str, Any]:
    """Only two scores, as typed or with a typo: the number of sessions decides inside each."""
    match = _typed(text, "query", "query", POPULAR_FUZZINESS)
    return {"dis_max": {"queries": [_first(match["typed"], AS_TYPED), _first(match["typo"], 1)]}}


def _product_query(text: str) -> dict[str, Any]:
    """By relevance, but a name that has the words as typed always comes before one that only looks alike
    ("headph": headphones, never "health", which a rare word's score would put first)."""
    match = _typed(text, "name.sayt", "name")
    return {
        "bool": {
            "should": [_first(match["typed"], AS_TYPED), match["typed"], match["typo"]],
            "minimum_should_match": 1,
        }
    }


def suggest_request(
    alias: str, text: str, filters: SearchFilters, queries: int, products: int = CANDIDATES
) -> list[dict[str, Any]]:
    """The four lines of the `_msearch`: suggestions, then products."""
    return [
        # The index appears with the first refresh; until then there are product names only.
        {"index": SUGGESTIONS, "ignore_unavailable": True},
        {
            "size": queries,
            "query": _popular_query(text),
            "sort": ["_score", {"sessions": "desc"}, {"searches": "desc"}],
            "track_total_hits": False,
        },
        {"index": alias},
        {
            "size": products,
            "_source": False,
            "docvalue_fields": ["in_stock"],
            "query": {
                "bool": {
                    "must": [_product_query(text)],
                    "filter": shopper_filters(filters),
                }
            },
            "sort": ["_score", {"template_id": "asc"}],
            "track_total_hits": True,
        },
    ]


def read_suggestions(response: Mapping[str, Any], text: str) -> Suggestions:
    """In-stock products first (FR3), each group by score. The typed text itself is not a suggestion."""
    try:
        popular, products = response["responses"]
        hits = products["hits"]
        in_stock: list[int] = []
        sold_out: list[int] = []
        for hit in hits["hits"]:
            available = (hit.get("fields", {}).get("in_stock") or [True])[0]
            (in_stock if available else sold_out).append(int(hit["_id"]))
        queries = [str(hit["_source"]["query"]) for hit in (popular.get("hits") or {}).get("hits", ())]
        return Suggestions(
            queries=tuple(query for query in queries if query != text.lower()),
            product_ids=(*in_stock, *sold_out),
            product_count=int(hits["total"]["value"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise MalformedResponse(f"unexpected suggestions ({type(error).__name__})") from error


def suggest(service: Any, alias: str, text: str, filters: SearchFilters, queries: int) -> Suggestions:
    """Raises EsUnavailable (down, slow) or MalformedResponse: the caller shows Odoo's own suggestions."""
    searches: Sequence[dict[str, Any]] = suggest_request(alias, text, filters, queries)
    return read_suggestions(
        service.guarded_suggestions(lambda client: _body(client.msearch(searches=searches))), text
    )
