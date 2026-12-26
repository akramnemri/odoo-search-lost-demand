"""Lost-demand detection, pure (Task 6.1b): services/lost_demand.py on crafted events with a known answer.

The events and the in-memory index are in lost_demand_cases.py; test_lost_demand_es.py runs the same
scenario on the real Elasticsearch.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from lost_demand_cases import (
    BY_HAND,
    END,
    S1,
    S2,
    STOCK,
    FakeEventIndex,
    add,
    at,
    click,
    scenario,
    search,
    search_id,
    view,
)

from services import lost_demand
from services.lost_demand import (
    OUT_OF_STOCK,
    UNSATISFIED,
    ZERO_RESULT,
    DetectionError,
    DetectionSettings,
    SearchPage,
    Window,
)

HOUR = 3600.0


def test_the_defaults_are_the_frozen_thresholds() -> None:
    frozen = DetectionSettings()  # ADR-010, tag m8-freeze: a change needs a new freeze and new campaigns
    assert (frozen.zero_result_min_searches, frozen.unsatisfied_min_searches) == (2, 3)
    assert (frozen.unsatisfied_min_rate, frozen.out_of_stock_min_score) == (0.5, 15)
    assert (frozen.min_sessions, frozen.answer_seconds, frozen.window_days) == (2, 120, 7)


def run(events: list[dict[str, Any]], settings: DetectionSettings = BY_HAND, stock=None):
    stock = STOCK if stock is None else stock
    asked: list[list[int]] = []

    def stock_of(ids: list[int]) -> dict[int, float]:
        asked.append(ids)
        return {i: stock[i] for i in ids if i in stock}

    detection = lost_demand.detect(FakeEventIndex(events).search, stock_of, settings, end=END)
    return detection, asked


def by_kind(detection, kind: str) -> dict[str, lost_demand.Signal]:
    return {signal.key: signal for signal in detection.signals if signal.kind == kind}


# --- the scenario: every rule and its edges at once ---


def test_the_scenario_gives_exactly_the_expected_signals() -> None:
    detection, asked = run(scenario())

    assert [(s.kind, s.key) for s in detection.signals] == [
        (ZERO_RESULT, "blue teapot"),
        (UNSATISFIED, "oak shelf"),
        (OUT_OF_STOCK, "101"),
    ]
    teapot = by_kind(detection, ZERO_RESULT)["blue teapot"]
    assert (teapot.value, teapot.sessions, teapot.previous_value, teapot.trend) == (3, 2, 1, "up")
    assert (teapot.first_seen, teapot.last_seen) == (at(3 * HOUR), at(HOUR))

    shelf = by_kind(detection, UNSATISFIED)["oak shelf"]
    assert (shelf.value, shelf.sessions, shelf.trend) == (5, 2, "up")
    assert shelf.details == {"searches": 6, "rate": pytest.approx(5 / 6)}

    sold_out = by_kind(detection, OUT_OF_STOCK)["101"]
    assert (sold_out.value, sold_out.sessions) == (15, 2)
    assert sold_out.details == {"views": 3, "clicks": 1, "add_to_cart": 2, "free_qty": 0.0}
    # Only the products above the score and session thresholds are looked up: 1 (clicks of the scenario's
    # searches, unknown to the stock: never out of stock), 101 and 102 (in stock); 103 scores 9.
    assert asked == [[1, 101, 102]]
    assert detection.window == Window(END - timedelta(days=7), END)
    assert detection.scanned["search_pages"] > 0


def test_the_same_events_and_end_give_the_same_signals() -> None:
    events = scenario()
    first, _ = run(events)
    second, _ = run(events)
    assert first.signals == second.signals


# --- zero-result ---


@pytest.mark.parametrize(
    ("sessions", "expected"),
    [
        ((S1, S1, S2), True),  # 3 searches, 2 sessions
        ((S1, S2), False),  # 2 searches
        ((S1, S1, S1), False),  # 1 session
    ],
)
def test_zero_result_thresholds(sessions: tuple[str, ...], expected: bool) -> None:
    events = [search(at(HOUR * (n + 1)), s, "teapot", 0) for n, s in enumerate(sessions)]
    detection, _ = run(events)
    assert ("teapot" in by_kind(detection, ZERO_RESULT)) is expected


def test_only_shop_traffic_of_shoppers_counts() -> None:
    events = [
        search(at(HOUR), S1, "teapot", 0),
        search(at(2 * HOUR), S2, "teapot", 0, traffic="human"),
        search(at(3 * HOUR), S1, "teapot", 0, traffic="eval"),
        search(at(4 * HOUR), S2, "teapot", 0, traffic="probe"),
        search(at(5 * HOUR), S1, "teapot", 0, source="rees46", traffic="replay"),
    ]
    detection, _ = run(events)
    assert by_kind(detection, ZERO_RESULT) == {}  # 2 counted searches only


def test_the_window_includes_its_start_and_excludes_its_end() -> None:
    start = END - timedelta(days=7)
    events = [
        search(start, S1, "teapot", 0),
        search(start + timedelta(seconds=1), S2, "teapot", 0),
        search(END - timedelta(milliseconds=1), S1, "teapot", 0),
        search(END, S2, "teapot", 0),
    ]
    detection, _ = run(events)
    assert by_kind(detection, ZERO_RESULT)["teapot"].value == 3


# --- unsatisfied ---


def pages(*specs: tuple[float, str, int]) -> list[SearchPage]:
    return [
        SearchPage(search_id=str(uuid.uuid4()), session=session, query="q", page=page, at=at(seconds))
        for seconds, session, page in specs
    ]


WINDOW = Window(END - timedelta(days=7), END)


def test_an_answer_at_the_answer_time_counts_one_second_later_not() -> None:
    first, second = pages((2 * HOUR, S1, 1), (HOUR, S2, 1))
    interactions = {
        first.search_id: first.at + timedelta(seconds=120),
        second.search_id: second.at + timedelta(seconds=121),
    }
    tallies = lost_demand.unsatisfied_tallies([first, second], interactions, WINDOW, 120)
    assert (tallies["q"].value, tallies["q"].details) == (1, {"searches": 2, "rate": 0.5})


def test_a_click_on_a_later_page_answers_its_search() -> None:
    first, later = pages((HOUR, S1, 1), (HOUR - 60, S1, 2))
    interactions = {later.search_id: later.at + timedelta(seconds=100)}  # 160 s after page 1
    assert lost_demand.unsatisfied_tallies([first, later], interactions, WINDOW, 120) == {}


def test_a_later_page_belongs_to_its_own_session_and_query() -> None:
    first, other_session = pages((HOUR, S1, 1), (HOUR - 60, S2, 2))
    interactions = {other_session.search_id: other_session.at + timedelta(seconds=10)}
    tallies = lost_demand.unsatisfied_tallies([first, other_session], interactions, WINDOW, 120)
    assert tallies["q"].details["searches"] == 1  # a later page is never a search of its own
    assert tallies["q"].value == 1


def test_a_later_page_belongs_to_the_latest_first_page_before_it() -> None:
    old, new, later = pages((2 * HOUR, S1, 1), (HOUR, S1, 1), (HOUR - 30, S1, 2))
    interactions = {later.search_id: later.at + timedelta(seconds=5)}
    tallies = lost_demand.unsatisfied_tallies([old, new, later], interactions, WINDOW, 120)
    assert (tallies["q"].value, tallies["q"].first) == (1, old.at)  # `new` answered, `old` not


def test_a_click_after_choosing_a_filter_answers_the_search() -> None:
    first, narrowed = pages((HOUR, S1, 1), (HOUR - 90, S1, 1))
    narrowed = replace(narrowed, refines=True)
    interactions = {narrowed.search_id: narrowed.at + timedelta(seconds=100)}
    assert lost_demand.unsatisfied_tallies([first, narrowed], interactions, WINDOW, 120) == {}

    unanswered = lost_demand.unsatisfied_tallies([first, narrowed], {}, WINDOW, 120)
    assert unanswered["q"].details["searches"] == 1  # one search, not two


def test_a_search_too_close_to_the_end_is_not_judged() -> None:
    judged, too_late = pages((121, S1, 1), (119, S2, 1))
    tallies = lost_demand.unsatisfied_tallies([judged, too_late], {}, WINDOW, 120)
    assert tallies["q"].details["searches"] == 1


def test_an_answer_logged_a_little_before_its_search_counts() -> None:
    # The Docker host clock steps back up to ~1.4 s (STATUS, open issues): never "unsatisfied" for that.
    (page,) = pages((HOUR, S1, 1))
    tallies = lost_demand.unsatisfied_tallies(
        [page], {page.search_id: page.at - timedelta(seconds=1)}, WINDOW, 120
    )
    assert tallies == {}


def test_unsatisfied_thresholds_count_rate_and_sessions() -> None:
    def detection_for(unsatisfied: int, answered: int, sessions: tuple[str, ...]):
        events = []
        for n in range(unsatisfied + answered):
            page = search(at(HOUR * (n + 1)), sessions[n % len(sessions)], "rug", 4)
            events.append(page)
            if n >= unsatisfied:
                events.append(click(at(HOUR * (n + 1)) + timedelta(seconds=5), S1, search_id(page)))
        return by_kind(run(events)[0], UNSATISFIED)

    assert "rug" in detection_for(5, 0, (S1, S2))
    assert "rug" not in detection_for(4, 0, (S1, S2))  # count below 5
    assert "rug" in detection_for(6, 4, (S1, S2))  # rate 0.6
    assert "rug" not in detection_for(5, 4, (S1, S2))  # rate 0.56
    assert "rug" not in detection_for(5, 0, (S1,))  # one session


def test_zero_result_searches_are_never_unsatisfied() -> None:
    events = [search(at(HOUR * (n + 1)), (S1, S2)[n % 2], "rug", 0) for n in range(6)]
    assert by_kind(run(events)[0], UNSATISFIED) == {}


def test_an_add_to_cart_with_the_search_id_answers() -> None:
    events = []
    for n in range(5):
        page = search(at(HOUR * (n + 1)), (S1, S2)[n % 2], "rug", 4)
        events += [page, add(at(HOUR * (n + 1)) + timedelta(seconds=30), S1, 7, search_id=search_id(page))]
    assert by_kind(run(events)[0], UNSATISFIED) == {}


# --- out-of-stock ---


def test_the_demand_score_and_the_stock_rule() -> None:
    events = [
        view(at(HOUR), S1, 5),
        click(at(2 * HOUR), S2, str(uuid.uuid4()), product=5),
        add(at(3 * HOUR), S2, 5),
    ]
    events.append(view(at(4 * HOUR), S1, 5))
    # 2 views + 1 click + 1 add = 2 + 2 + 5 = 9: below 10
    assert by_kind(run(events, stock={5: 0.0})[0], OUT_OF_STOCK) == {}
    events.append(view(at(5 * HOUR), S1, 5))  # 10
    assert by_kind(run(events, stock={5: 0.0})[0], OUT_OF_STOCK)["5"].value == 10
    assert by_kind(run(events, stock={5: -2.0})[0], OUT_OF_STOCK)["5"].details["free_qty"] == -2.0
    assert by_kind(run(events, stock={5: 0.5})[0], OUT_OF_STOCK) == {}
    assert by_kind(run(events, stock={})[0], OUT_OF_STOCK) == {}  # not storable or deleted


def test_out_of_stock_needs_two_sessions_and_asks_no_stock_otherwise() -> None:
    events = [add(at(HOUR * (n + 1)), S1, 5) for n in range(3)]  # 15 points, one session
    detection, asked = run(events, stock={5: 0.0})
    assert (by_kind(detection, OUT_OF_STOCK), asked) == ({}, [])


# --- trend ---


@pytest.mark.parametrize(
    ("current", "previous", "expected"),
    [(3, 0, "up"), (0, 0, "flat"), (13, 10, "up"), (12, 10, "flat"), (8, 10, "flat"), (7, 10, "down")],
)
def test_trend(current: float, previous: float, expected: str) -> None:
    assert lost_demand.trend(current, previous, 0.2) == expected


def test_the_trend_compares_with_the_window_before() -> None:
    events = [search(at(HOUR * n), (S1, S2)[n % 2], "teapot", 0) for n in (1, 2, 3, 4)]
    events += [search(at(8 * 24 * HOUR + HOUR * n), S1, "teapot", 0) for n in (1, 2, 3, 4, 5)]
    teapot = by_kind(run(events)[0], ZERO_RESULT)["teapot"]
    assert (teapot.value, teapot.previous_value, teapot.trend) == (4, 5, "flat")  # -20 % is not below -20 %


# --- settings ---


def test_settings_from_parameters_with_defaults_for_missing_or_bad_values() -> None:
    stored = {
        "website_sale_lost_demand.detect_window_days": "3",
        "website_sale_lost_demand.detect_unsatisfied_min_rate": "0.75",
        "website_sale_lost_demand.detect_min_sessions": "0",  # invalid: at least 1
        "website_sale_lost_demand.detect_answer_seconds": "soon",  # unreadable
        "website_sale_lost_demand.detect_trend_band": False,  # Odoo's "not set"
    }
    settings, rejected = lost_demand.settings_from(stored.get)
    assert (settings.window_days, settings.unsatisfied_min_rate) == (3, 0.75)
    assert (settings.min_sessions, settings.answer_seconds, settings.trend_band) == (2, 120, 0.2)
    assert sorted(rejected) == [
        "website_sale_lost_demand.detect_answer_seconds",
        "website_sale_lost_demand.detect_min_sessions",
    ]


@pytest.mark.parametrize(
    "values",
    [
        {"window_days": 0},
        {"min_sessions": -1},
        {"answer_seconds": 1.5},
        {"zero_result_min_searches": True},
        {"unsatisfied_min_rate": 0.0},
        {"unsatisfied_min_rate": 1.1},
        {"trend_band": -0.1},
    ],
)
def test_invalid_settings_are_refused(values: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        DetectionSettings(**values)


def test_the_window_ends_at_the_second_in_utc() -> None:
    window = Window.ending(datetime(2026, 12, 16, 13, 0, 0, 999_000, tzinfo=UTC), 7)
    assert (window.end, window.start) == (
        datetime(2026, 12, 16, 13, tzinfo=UTC),
        datetime(2026, 12, 9, 13, tzinfo=UTC),
    )
    assert window.previous() == Window(
        datetime(2026, 12, 2, 13, tzinfo=UTC), datetime(2026, 12, 9, 13, tzinfo=UTC)
    )


# --- reading Elasticsearch's answers ---


def test_composite_pages_are_all_read() -> None:
    index = FakeEventIndex([search(at(HOUR * n), S1, f"q{n}", 0) for n in range(1, 8)])
    filters = lost_demand.counted_events(WINDOW, "search")
    buckets = list(
        lost_demand.composite_buckets(
            index.search, filters, [{"q": {"terms": {"field": "search.query_normalized"}}}], page_size=3
        )
    )
    assert [b["key"]["q"] for b in buckets] == [f"q{n}" for n in range(1, 8)]
    assert len(index.requests) == 3
    assert "after" not in index.requests[0]["aggs"]["g"]["composite"]
    assert index.requests[1]["aggs"]["g"]["composite"]["after"] == {"q": "q3"}


@pytest.mark.parametrize("answer", [{}, {"aggregations": {}}, {"aggregations": {"g": {"buckets": None}}}, []])
def test_an_unreadable_answer_is_a_detection_error(answer: Any) -> None:
    with pytest.raises(DetectionError):
        lost_demand.detect(lambda body: answer, lambda ids: {}, end=END)


def test_a_bad_date_in_an_answer_is_a_detection_error() -> None:
    with pytest.raises(DetectionError):
        lost_demand.from_millis("yesterday")
