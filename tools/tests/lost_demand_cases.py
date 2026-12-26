"""Crafted shop events with a known answer for the lost-demand detection (Task 6.1b), and a small in-memory
event index answering the requests of services/lost_demand.py.

`FakeEventIndex` evaluates only what the service sends (bool filter of term / terms / range; one composite
aggregation with terms sources and cardinality / min / max / filter sub-aggregations). The same events run
on the real Elasticsearch in test_lost_demand_es.py, which checks that the fake and the cluster agree.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from services import lost_demand

END = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)  # the end of the window of every case


# The scenarios of these tests are counted by hand for these values; the shop's defaults are a separate test.
BY_HAND = lost_demand.DetectionSettings(
    zero_result_min_searches=3,
    unsatisfied_min_searches=5,
    unsatisfied_min_rate=0.6,
    out_of_stock_min_score=10,
)


def at(seconds_before_end: float) -> datetime:
    return END - timedelta(seconds=seconds_before_end)


def stamp(moment: datetime) -> str:
    return lost_demand.iso(moment)


def event(
    kind: str,
    when: datetime,
    session: str,
    *,
    traffic: str = "virtual",
    source: str = "shop",
    **parts: Any,
) -> dict[str, Any]:
    """A canonical event (04 §7) with only the fields detection reads. `parts`: nested objects."""
    built = {
        "@timestamp": stamp(when),
        "event": {"id": str(uuid.uuid4()), "type": kind},
        "source": source,
        "traffic": traffic,
        "session": {"id": session},
    }
    built.update(parts)
    return built


def search(
    when: datetime, session: str, query: str, results: int, page: int = 1, **kw: Any
) -> dict[str, Any]:
    search_id = kw.pop("search_id", str(uuid.uuid4()))
    chosen = {"filters": filters} if (filters := kw.pop("filters", None)) else {}
    return event(
        "search",
        when,
        session,
        search={"id": search_id, "query_normalized": query, "result_count": results, "page": page, **chosen},
        **kw,
    )


def click(when: datetime, session: str, search_id: str, product: int = 1, **kw: Any) -> dict[str, Any]:
    return event(
        "click", when, session, search={"id": search_id, "position": 1}, product={"id": str(product)}, **kw
    )


def add(
    when: datetime, session: str, product: int, search_id: str | None = None, **kw: Any
) -> dict[str, Any]:
    parts: dict[str, Any] = {"product": {"id": str(product)}, "cart": {"quantity": 1}}
    if search_id:
        parts["search"] = {"id": search_id}
    return event("add_to_cart", when, session, **parts, **kw)


def view(when: datetime, session: str, product: int, **kw: Any) -> dict[str, Any]:
    return event("product_view", when, session, product={"id": str(product)}, **kw)


def search_id(built: Mapping[str, Any]) -> str:
    return built["search"]["id"]


# --- the in-memory index ---


def _get(document: Mapping[str, Any], path: str) -> Any:
    if path in document:  # "@timestamp"
        return document[path]
    value: Any = document
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return None
        value = value[part]
    return value


def _millis(text: str) -> int:
    return round(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)


def _comparable(path: str, value: Any) -> Any:
    return _millis(value) if path == "@timestamp" and isinstance(value, str) else value


def _matches(document: Mapping[str, Any], clause: Mapping[str, Any]) -> bool:
    ((kind, spec),) = clause.items()
    if kind == "bool":  # one of should / must_not
        ((rule, clauses),) = spec.items()
        return any(_matches(document, c) for c in clauses) == {"should": True, "must_not": False}[rule]
    if kind == "exists":
        return _get(document, spec["field"]) is not None
    ((path, expected),) = spec.items()
    value = _get(document, path)
    if value is None:
        return False
    if kind == "term":
        return value == expected
    if kind == "terms":
        return value in expected
    if kind == "range":
        value = _comparable(path, value)
        checks = {"gte": value.__ge__, "gt": value.__gt__, "lt": value.__lt__, "lte": value.__le__}
        return all(checks[op](_comparable(path, bound)) for op, bound in expected.items())
    raise AssertionError(f"query clause the fake does not know: {kind}")


def _sub_aggregations(documents: list[Mapping[str, Any]], aggs: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, spec in aggs.items():
        ((kind, body),) = spec.items()
        if kind == "cardinality":
            result[name] = {"value": len({_get(d, body["field"]) for d in documents} - {None})}
        elif kind in ("min", "max"):
            values = [_comparable(body["field"], _get(d, body["field"])) for d in documents]
            result[name] = {"value": float((min if kind == "min" else max)(values))}
        elif kind == "filter":
            result[name] = {"doc_count": sum(_matches(d, body) for d in documents)}
        else:
            raise AssertionError(f"aggregation the fake does not know: {kind}")
    return result


class FakeEventIndex:
    def __init__(self, events: list[Mapping[str, Any]]) -> None:
        self.events = list(events)
        self.requests: list[Mapping[str, Any]] = []

    def search(self, body: Mapping[str, Any]) -> dict[str, Any]:
        self.requests.append(body)
        documents = [d for d in self.events if all(_matches(d, c) for c in body["query"]["bool"]["filter"])]
        group = body["aggs"]["g"]
        composite = group["composite"]
        names = [next(iter(source)) for source in composite["sources"]]
        paths = [
            source[name]["terms"]["field"] for source, name in zip(composite["sources"], names, strict=True)
        ]
        buckets: dict[tuple[Any, ...], list[Mapping[str, Any]]] = {}
        for document in documents:
            key = tuple(_comparable(path, _get(document, path)) for path in paths)
            if None not in key:
                buckets.setdefault(key, []).append(document)
        keys = sorted(buckets)
        if "after" in composite:
            after = tuple(composite["after"][name] for name in names)
            keys = [key for key in keys if key > after]
        page = keys[: composite["size"]]
        answer_buckets = [
            {
                "key": dict(zip(names, key, strict=True)),
                "doc_count": len(buckets[key]),
                **_sub_aggregations(buckets[key], group.get("aggs", {})),
            }
            for key in page
        ]
        g: dict[str, Any] = {"buckets": answer_buckets}
        if page:
            g["after_key"] = dict(zip(names, page[-1], strict=True))
        return {"aggregations": {"g": g}}


# --- one scenario with every rule and its edges (used by the pure and the Elasticsearch tests) ---

S1, S2, S3 = ("a" * 64, "b" * 64, "c" * 64)
STOCK = {101: 0.0, 102: 4.0, 103: 0.0}  # 101 sold out, 102 in stock, 103 sold out but too little demand


def scenario() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    hour = 3600.0

    # zero-result "blue teapot": 3 searches, 2 sessions -> signal; previous window had 1 -> trend up
    events += [search(at(hour * n), s, "blue teapot", 0) for n, s in ((1, S1), (2, S1), (3, S2))]
    events.append(search(at(8 * 24 * hour), S1, "blue teapot", 0))  # previous window
    # zero-result "green kettle": 3 searches, 1 session -> no signal
    events += [search(at(hour * n), S3, "green kettle", 0) for n in (1, 2, 3)]
    # zero-result "red mug": 2 searches -> no signal; plus eval and REES46 events that never count
    events += [search(at(hour), S1, "red mug", 0), search(at(2 * hour), S2, "red mug", 0)]
    events += [
        search(at(3 * hour), S3, "red mug", 0, traffic="eval"),
        search(at(4 * hour), S3, "red mug", 0, source="rees46", traffic="replay"),
        search(at(5 * hour), S3, "red mug", 0, traffic="probe"),
    ]
    # nothing left under a brand, price or stock filter: not a missing product, never counts
    events += [
        search(at(hour * n), S3, "red mug", 0, filters=chosen)
        for n, chosen in ((6, {"brand": "acme"}), (7, {"price_max": 9.99}), (8, {"in_stock_only": True}))
    ]
    # outside the window: before it (8 days is the previous window, 15 days is neither) and at its end
    events.append(search(at(15 * 24 * hour), S2, "red mug", 0))
    events.append(search(END, S3, "red mug", 0))  # the end is excluded

    # unsatisfied "oak shelf": 6 page-1 searches with results in 2 sessions; 1 answered by a click at 120 s,
    # 5 left -> rate 5/6 >= 0.6 -> signal
    shelf = [search(at(hour * n), S1 if n % 2 else S2, "oak shelf", 12) for n in range(1, 7)]
    events += shelf
    events.append(click(at(hour * 1) + timedelta(seconds=120), S1, search_id(shelf[0])))
    # a click 121 s after the search does not answer it (shelf[1] stays unsatisfied)
    events.append(click(at(hour * 2) + timedelta(seconds=121), S2, search_id(shelf[1])))

    # "steel pan": 5 page-1 searches in 2 sessions, 2 answered (an add-to-cart, a click on page 2) -> 3
    # unsatisfied: below b = 5 -> no signal
    pan = [search(at(hour * n), S1 if n % 2 else S3, "steel pan", 9) for n in range(1, 6)]
    events += pan
    events.append(add(at(hour * 1) + timedelta(seconds=30), S1, 101, search_id=search_id(pan[0])))
    page_two = search(at(hour * 2) + timedelta(seconds=60), S3, "steel pan", 9, page=2)
    events.append(page_two)
    events.append(click(at(hour * 2) + timedelta(seconds=170), S3, search_id(page_two)))  # 110 s after page 2

    # "wool rug": 5 unsatisfied page-1 searches out of 9 (rate 0.56 < 0.6) -> no signal
    rug = [search(at(hour * n), S1 if n % 2 else S2, "wool rug", 30) for n in range(1, 10)]
    events += rug
    events += [
        click(at(hour * n) + timedelta(seconds=10), S1 if n % 2 else S2, search_id(rug[n - 1]))
        for n in (1, 2, 3, 4)
    ]
    # "wool rug" narrowed by a filter, twice in 2 sessions: part of the search before, never one of its own
    events += [
        search(
            at(hour * n) + timedelta(seconds=20),
            S1 if n % 2 else S2,
            "wool rug",
            4,
            filters={"price_min": 25.0},
        )
        for n in (8, 9)
    ]
    # extra later pages never count as searches of their own
    events += [search(at(hour * 9) + timedelta(seconds=5 * p), S1, "wool rug", 30, page=p) for p in (2, 3)]

    # "cork board": 5 unsatisfied page-1 searches in 2 sessions, but the last one is 60 s before the end:
    # not judged yet -> 4 judged -> no signal
    board = [search(at(hour * n), S1 if n % 2 else S2, "cork board", 5) for n in (1, 2, 3, 4)]
    board.append(search(at(60), S1, "cork board", 5))
    events += board

    # out-of-stock: product 101 (sold out): 3 views + 1 click + 2 adds (one is the "steel pan" add above)
    # = 3 + 2 + 10 = 15, in 2 sessions -> signal
    events += [view(at(hour * n), S2, 101) for n in (1, 2, 3)]
    events.append(add(at(hour * 4), S2, 101))
    events.append(click(at(hour * 5), S1, str(uuid.uuid4()), product=101))  # from a search not in the window
    # product 102 (in stock): 15 points, 2 sessions -> no signal
    events += [add(at(hour * n), s, 102) for n, s in ((1, S1), (2, S2), (3, S1))]
    # product 103 (sold out): 9 points -> no signal
    events += [
        add(at(hour), S1, 103),
        view(at(hour * 2), S2, 103),
        view(at(hour * 3), S2, 103),
        view(at(hour * 4), S2, 103),
        view(at(hour * 5), S2, 103),
    ]
    return events
