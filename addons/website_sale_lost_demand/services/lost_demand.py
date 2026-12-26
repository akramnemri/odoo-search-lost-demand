"""Lost-demand detection (Task 6.1b, FR8): shop events in Elasticsearch -> lost-demand signals.

Definitions: docs/ai/04_DATA_SEARCH_EVALUATION.md §8.2 and docs/evaluation/protocol.md §5.1. Pure Python, no
`odoo` import: the caller gives `search(body) -> answer` (one request to the event stream) and, for the
out-of-stock signal, `stock_of(template IDs) -> {template ID: free quantity}`. models/lost_demand_detector.py
wires both in Odoo; tools/tests/test_lost_demand_es.py runs the same code on a throwaway stream.

Events considered: `source = shop`, `traffic` human or virtual (never eval, probe or REES46 replay), with
`@timestamp` in the window [end - W, end). Three signals:

- zero-result query: search events with `result_count = 0` for one normalized query: count >= a and distinct
  sessions >= m (Elasticsearch `composite` + `cardinality`);
- unsatisfied query: page-1 searches with results (supervisor's decision 2026-12-16: a search is its first
  page; its later pages count as part of it) that got no click or add-to-cart carrying the `search.id` of one
  of their pages within the answer time of that page: unsatisfied count >= b, unsatisfied rate >= r, distinct
  sessions >= m. A page-1 search less than the answer time before the window's end is not judged yet. The
  pages and the first interaction per search ID come from `composite` aggregations; the rest runs here, so the
  session counts of this signal are exact;
- filters of the results page (Task 9.2): a search narrowed by brand, price or stock belongs to the shopper's
  search before it, like a later page. It never counts by itself (no result under a narrow filter is not a
  missing product), and a click on it answers the search it refines;
- out-of-stock demand: per product, score = 1 x product views + 2 x clicks + 5 x add-to-cart >= c, distinct
  sessions >= m, and the product's free quantity <= 0 now (`stock_of`; products it does not return, such as
  services or deleted products, are never out of stock).

Trend: the same value over the previous window [end - 2W, end - W): `up` above +band, `down` below -band,
else `flat`; `up` when the previous value is 0 and the current one is not.

`cardinality` (zero-result and out-of-stock sessions) is an approximate count; with `precision_threshold` 1000
it is close to exact below about 1,000 sessions per query or product (Elasticsearch docs, cardinality
aggregation). The thresholds compare against small numbers (default 2).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

Search = Callable[[Mapping[str, Any]], Mapping[str, Any]]
StockOf = Callable[[list[int]], Mapping[int, float]]

ZERO_RESULT = "zero_result_query"
UNSATISFIED = "unsatisfied_query"
OUT_OF_STOCK = "out_of_stock_demand"
KINDS = (ZERO_RESULT, UNSATISFIED, OUT_OF_STOCK)

SOURCE = "shop"
COUNTED_TRAFFIC = ("human", "virtual")
VIEW_WEIGHT, CLICK_WEIGHT, ADD_WEIGHT = 1, 2, 5
NARROWING_FILTERS = ("brand", "price_min", "price_max", "in_stock_only")
PAGE_SIZE = 1000  # composite buckets per request
PRECISION_THRESHOLD = 1000  # cardinality: exact enough below this many distinct sessions
UP, DOWN, FLAT = "up", "down", "flat"


class DetectionError(Exception):
    """The event stream answered something this service cannot read (never a shopper-facing error)."""


@dataclass(frozen=True)
class DetectionSettings:
    """Thresholds of 04 §8.2, stored as Odoo system parameters (models/res_config_settings.py). The defaults
    of a, b, r and c were chosen in campaign D1 and frozen for the evaluation (ADR-010)."""

    window_days: int = 7
    zero_result_min_searches: int = 2  # a
    unsatisfied_min_searches: int = 3  # b
    unsatisfied_min_rate: float = 0.5  # r
    out_of_stock_min_score: int = 15  # c
    min_sessions: int = 2  # m
    answer_seconds: int = 120
    trend_band: float = 0.2

    def __post_init__(self) -> None:
        for name in (
            "window_days",
            "zero_result_min_searches",
            "unsatisfied_min_searches",
            "out_of_stock_min_score",
            "min_sessions",
            "answer_seconds",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a whole number of at least 1, not {value!r}")
        if not 0.0 < self.unsatisfied_min_rate <= 1.0:
            raise ValueError("unsatisfied_min_rate must be above 0 and at most 1")
        if not 0.0 <= self.trend_band < 10.0:
            raise ValueError("trend_band must be between 0 and 10 (a fraction: 0.2 = 20 %)")


PARAMETER_PREFIX = "website_sale_lost_demand.detect_"


def settings_from(get_param: Callable[[str], Any]) -> tuple[DetectionSettings, list[str]]:
    """The settings stored as system parameters `website_sale_lost_demand.detect_<field>` (strings), and the
    names of the parameters that were unreadable or invalid: those keep their default (04 §8.2)."""
    defaults = DetectionSettings()
    values: dict[str, Any] = {}
    rejected = []
    for name, default in vars(defaults).items():
        raw = get_param(PARAMETER_PREFIX + name)
        if raw in (None, False, ""):
            continue
        try:
            value = type(default)(float(raw)) if isinstance(default, float) else int(str(raw).strip())
            DetectionSettings(**{name: value})  # check this one value alone
        except (TypeError, ValueError):
            rejected.append(PARAMETER_PREFIX + name)
            continue
        values[name] = value
    return DetectionSettings(**values), rejected


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime

    @classmethod
    def ending(cls, end: datetime | None, days: int) -> Window:
        """The window of `days` days ending at `end` (default: now), to the second, in UTC."""
        end = (end or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
        return cls(end - timedelta(days=days), end)

    def previous(self) -> Window:
        return Window(self.start - (self.end - self.start), self.start)


@dataclass(frozen=True)
class Signal:
    """One detected gap. `key`: the normalized query, or the product template ID (as text) for out-of-stock.
    `value`: what the threshold and the trend compare: searches (zero-result), unsatisfied searches, or the
    demand score (out-of-stock). `details`: the parts of the value (rate, views, clicks...)."""

    kind: str
    key: str
    value: float
    sessions: int
    first_seen: datetime
    last_seen: datetime
    previous_value: float
    trend: str
    details: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Detection:
    window: Window
    settings: DetectionSettings
    signals: list[Signal]
    scanned: Mapping[str, int]  # how much was read, for the run record (6.2) and the report


# --- small helpers ---


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def from_millis(value: Any) -> datetime:
    """A date from an aggregation (`min`/`max` value or a composite key: epoch milliseconds)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise DetectionError(f"not a date in milliseconds: {value!r}")
    return datetime.fromtimestamp(value / 1000.0, UTC)


def trend(current: float, previous: float, band: float) -> str:
    if previous <= 0:
        return UP if current > 0 else FLAT
    change = (current - previous) / previous
    if change > band:
        return UP
    if change < -band:
        return DOWN
    return FLAT


def counted_events(window: Window, *types: str) -> list[dict[str, Any]]:
    """The filters every signal shares: shop events of counted traffic, of `types`, inside `window`."""
    return [
        {"term": {"source": SOURCE}},
        {"terms": {"traffic": list(COUNTED_TRAFFIC)}},
        {"terms": {"event.type": list(types)}},
        {"range": {"@timestamp": {"gte": iso(window.start), "lt": iso(window.end)}}},
    ]


def narrowed(chosen: bool) -> dict[str, Any]:
    """Searches with (or without) a brand, price or stock filter; the category of the page is not one."""
    fields = [{"exists": {"field": f"search.filters.{name}"}} for name in NARROWING_FILTERS]
    return {"bool": {"should" if chosen else "must_not": fields}}


def composite_buckets(
    search: Search,
    filters: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    aggs: Mapping[str, Any] | None = None,
    page_size: int = PAGE_SIZE,
) -> Iterator[Mapping[str, Any]]:
    """Every bucket of a `composite` aggregation, page after page (`after_key`). Documents missing a source
    field are left out by Elasticsearch (no `missing_bucket`)."""
    after = None
    while True:
        composite: dict[str, Any] = {"size": page_size, "sources": sources}
        if after is not None:
            composite["after"] = after
        group: dict[str, Any] = {"composite": composite}
        if aggs:
            group["aggs"] = dict(aggs)
        body = {
            "size": 0,
            "track_total_hits": False,
            "query": {"bool": {"filter": filters}},
            "aggs": {"g": group},
        }
        try:
            result = search(body)["aggregations"]["g"]
            buckets = result["buckets"]
        except (KeyError, TypeError) as error:
            raise DetectionError(f"unexpected aggregation answer ({type(error).__name__})") from error
        if not isinstance(buckets, list):
            raise DetectionError("unexpected aggregation answer (buckets is not a list)")
        yield from buckets
        after = result.get("after_key")
        if not buckets or after is None or len(buckets) < page_size:
            return


def _terms(name: str, path: str) -> dict[str, Any]:
    return {name: {"terms": {"field": path}}}


def _sessions_first_last() -> dict[str, Any]:
    return {
        "sessions": {"cardinality": {"field": "session.id", "precision_threshold": PRECISION_THRESHOLD}},
        "first": {"min": {"field": "@timestamp"}},
        "last": {"max": {"field": "@timestamp"}},
    }


# --- zero-result queries ---


@dataclass(frozen=True)
class Tally:
    value: float
    sessions: int
    first: datetime
    last: datetime
    details: Mapping[str, float] = field(default_factory=dict)


def zero_result_tallies(search: Search, window: Window) -> dict[str, Tally]:
    filters = [*counted_events(window, "search"), {"term": {"search.result_count": 0}}, narrowed(False)]
    tallies = {}
    for bucket in composite_buckets(
        search, filters, [_terms("q", "search.query_normalized")], _sessions_first_last()
    ):
        tallies[str(bucket["key"]["q"])] = Tally(
            value=bucket["doc_count"],
            sessions=int(bucket["sessions"]["value"]),
            first=from_millis(bucket["first"]["value"]),
            last=from_millis(bucket["last"]["value"]),
        )
    return tallies


# --- unsatisfied queries ---


@dataclass(frozen=True)
class SearchPage:
    search_id: str
    session: str
    query: str
    page: int
    at: datetime
    refines: bool = False  # narrowed by a filter: part of the search before it


def search_pages(search: Search, window: Window) -> list[SearchPage]:
    """Every search page with results in `window` (one search event per page, each with its own ID)."""
    with_results = [*counted_events(window, "search"), {"range": {"search.result_count": {"gt": 0}}}]
    sources = [
        _terms("id", "search.id"),
        _terms("session", "session.id"),
        _terms("q", "search.query_normalized"),
        _terms("page", "search.page"),
        _terms("at", "@timestamp"),
    ]
    return [
        SearchPage(
            search_id=str(key["id"]),
            session=str(key["session"]),
            query=str(key["q"]),
            page=int(key["page"]),
            at=from_millis(key["at"]),
            refines=refines,
        )
        for refines in (False, True)
        for key in (
            bucket["key"] for bucket in composite_buckets(search, [*with_results, narrowed(refines)], sources)
        )
    ]


def first_interactions(search: Search, window: Window) -> dict[str, datetime]:
    """Search ID -> time of the first click or add-to-cart carrying it, in `window`."""
    filters = counted_events(window, "click", "add_to_cart")
    aggs = {"first": {"min": {"field": "@timestamp"}}}
    return {
        str(bucket["key"]["id"]): from_millis(bucket["first"]["value"])
        for bucket in composite_buckets(search, filters, [_terms("id", "search.id")], aggs)
    }


def unsatisfied_tallies(
    pages: Iterable[SearchPage], interactions: Mapping[str, datetime], window: Window, answer_seconds: int
) -> dict[str, Tally]:
    """Per normalized query: page-1 searches with results judged in `window`, and the unsatisfied ones.

    A later page (page > 1), or a page narrowed by a filter, belongs to the latest page-1 search of the same
    session and query before it. A
    search is answered when a click or an add-to-cart carries the ID of one of its pages at most
    `answer_seconds` after that page; an interaction logged before its page also answers it (the Docker host
    clock steps back up to ~1.4 s; a search ID only exists once its page was served). A page-1 search later
    than `window.end - answer_seconds` is not judged (its answer may still come); its later pages still belong
    to it. Interactions are read up to the window's end only, so a later page shown in the last seconds of the
    window can miss an answer that came after the end."""
    answer = timedelta(seconds=answer_seconds)
    judged_until = window.end - answer
    # (session, query) -> pages of the current search, oldest first
    current: dict[tuple[str, str], list[SearchPage]] = {}
    searches: list[list[SearchPage]] = []
    for page in sorted(pages, key=lambda p: (p.at, p.page, p.search_id)):
        thread = (page.session, page.query)
        if page.page == 1 and not page.refines:
            current[thread] = [page]
            searches.append(current[thread])
        elif thread in current:
            current[thread].append(page)
        # a later or narrowed page without its first page in the window (it began before) is ignored

    counts: dict[str, dict[str, Any]] = {}
    for search_pages_ in searches:
        first = search_pages_[0]
        if first.at > judged_until:
            continue
        answered = any(
            page.search_id in interactions and interactions[page.search_id] - page.at <= answer
            for page in search_pages_
        )
        entry = counts.setdefault(first.query, {"searches": 0, "unsatisfied": [], "sessions": set()})
        entry["searches"] += 1
        if not answered:
            entry["unsatisfied"].append(first.at)
            entry["sessions"].add(first.session)

    tallies = {}
    for query, entry in counts.items():
        unsatisfied = entry["unsatisfied"]
        if not unsatisfied:
            continue
        tallies[query] = Tally(
            value=len(unsatisfied),
            sessions=len(entry["sessions"]),
            first=min(unsatisfied),
            last=max(unsatisfied),
            details={"searches": entry["searches"], "rate": len(unsatisfied) / entry["searches"]},
        )
    return tallies


# --- out-of-stock demand ---


def demand_tallies(search: Search, window: Window) -> dict[str, Tally]:
    """Per product (template ID as text): views, clicks, adds, score, sessions."""
    filters = counted_events(window, "product_view", "click", "add_to_cart")
    aggs = {
        **_sessions_first_last(),
        "views": {"filter": {"term": {"event.type": "product_view"}}},
        "clicks": {"filter": {"term": {"event.type": "click"}}},
        "adds": {"filter": {"term": {"event.type": "add_to_cart"}}},
    }
    tallies = {}
    for bucket in composite_buckets(search, filters, [_terms("product", "product.id")], aggs):
        views, clicks, adds = (bucket[name]["doc_count"] for name in ("views", "clicks", "adds"))
        tallies[str(bucket["key"]["product"])] = Tally(
            value=VIEW_WEIGHT * views + CLICK_WEIGHT * clicks + ADD_WEIGHT * adds,
            sessions=int(bucket["sessions"]["value"]),
            first=from_millis(bucket["first"]["value"]),
            last=from_millis(bucket["last"]["value"]),
            details={"views": views, "clicks": clicks, "add_to_cart": adds},
        )
    return tallies


def template_id(key: str) -> int | None:
    """The Odoo template ID of a shop product key, or None (shop events always carry one)."""
    return int(key) if key.isascii() and key.isdigit() and int(key) > 0 else None


# --- the three rules ---


def _signal(kind: str, key: str, tally: Tally, previous: Tally | None, band: float, **extra: float) -> Signal:
    previous_value = previous.value if previous else 0.0
    return Signal(
        kind=kind,
        key=key,
        value=tally.value,
        sessions=tally.sessions,
        first_seen=tally.first,
        last_seen=tally.last,
        previous_value=previous_value,
        trend=trend(tally.value, previous_value, band),
        details={**tally.details, **extra},
    )


def zero_result_signals(
    current: Mapping[str, Tally], previous: Mapping[str, Tally], settings: DetectionSettings
) -> list[Signal]:
    return [
        _signal(ZERO_RESULT, query, tally, previous.get(query), settings.trend_band)
        for query, tally in current.items()
        if tally.value >= settings.zero_result_min_searches and tally.sessions >= settings.min_sessions
    ]


def unsatisfied_signals(
    current: Mapping[str, Tally], previous: Mapping[str, Tally], settings: DetectionSettings
) -> list[Signal]:
    return [
        _signal(UNSATISFIED, query, tally, previous.get(query), settings.trend_band)
        for query, tally in current.items()
        if tally.value >= settings.unsatisfied_min_searches
        and tally.details["rate"] >= settings.unsatisfied_min_rate
        and tally.sessions >= settings.min_sessions
    ]


def out_of_stock_signals(
    current: Mapping[str, Tally],
    previous: Mapping[str, Tally],
    settings: DetectionSettings,
    stock_of: StockOf,
) -> list[Signal]:
    candidates = {
        key: tally
        for key, tally in current.items()
        if tally.value >= settings.out_of_stock_min_score
        and tally.sessions >= settings.min_sessions
        and template_id(key) is not None
    }
    if not candidates:
        return []
    stock = stock_of(sorted(template_id(key) for key in candidates))
    signals = []
    for key, tally in candidates.items():
        free = stock.get(template_id(key))
        if free is not None and free <= 0:
            signals.append(
                _signal(OUT_OF_STOCK, key, tally, previous.get(key), settings.trend_band, free_qty=free)
            )
    return signals


def _order(signal: Signal) -> tuple[int, float, str]:
    return (KINDS.index(signal.kind), -signal.value, signal.key)


def detect(
    search: Search,
    stock_of: StockOf,
    settings: DetectionSettings | None = None,
    end: datetime | None = None,
) -> Detection:
    """Every signal of the window ending at `end` (default: now). Reads only; the same events and the same
    `end` give the same signals. Raises DetectionError for an answer it cannot read; the caller's `search`
    raises its own errors when Elasticsearch is unavailable."""
    settings = settings or DetectionSettings()
    window = Window.ending(end, settings.window_days)
    before = window.previous()

    zero_now, zero_before = zero_result_tallies(search, window), zero_result_tallies(search, before)
    pages_now, pages_before = search_pages(search, window), search_pages(search, before)
    unsat_now = unsatisfied_tallies(
        pages_now, first_interactions(search, window), window, settings.answer_seconds
    )
    unsat_before = unsatisfied_tallies(
        pages_before, first_interactions(search, before), before, settings.answer_seconds
    )
    demand_now, demand_before = demand_tallies(search, window), demand_tallies(search, before)

    signals = [
        *zero_result_signals(zero_now, zero_before, settings),
        *unsatisfied_signals(unsat_now, unsat_before, settings),
        *out_of_stock_signals(demand_now, demand_before, settings, stock_of),
    ]
    return Detection(
        window=window,
        settings=settings,
        signals=sorted(signals, key=_order),
        scanned={
            "zero_result_queries": len(zero_now),
            "search_pages": len(pages_now),
            "products_with_demand": len(demand_now),
        },
    )
