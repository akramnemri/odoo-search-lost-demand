"""Lost-demand detection on the running Elasticsearch (Task 6.1b): `uv run shop test events`.

Marked `es`. The crafted scenario of lost_demand_cases.py is written (as `shop_tools`, by the module's own
sender) to a throwaway stream `shop-events-test-<id>` with the template, pipeline and rules of `shop-events`,
then services/lost_demand.py runs its real queries on it. The answer must be the known one, and the same as
the in-memory index's (test_lost_demand.py), so the pure tests stand for the cluster. The stream is deleted
at the end. `odoo_app` (the module's user) reads `shop-events` only, so this runs as `shop_tools`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from conftest import REPO_ROOT
from lost_demand_cases import BY_HAND, END, STOCK, FakeEventIndex, scenario
from test_module_events_es import HttpBulkClient

from services import lost_demand
from services.event_sender import send_events
from shoptools import events
from shoptools.events import EsCall

pytestmark = pytest.mark.es


@pytest.fixture(scope="module")
def tools() -> EsCall:
    return events.es_caller("shop_tools", events.password_of(REPO_ROOT, "SHOP_TOOLS_ES_PASSWORD"))


@pytest.fixture(scope="module")
def loaded(tools: EsCall) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    name = f"{events.STREAM}-test-{uuid.uuid4().hex[:12]}"
    built = scenario()
    try:
        outcome = send_events(HttpBulkClient(tools), built, name)
        assert (len(outcome.delivered), outcome.error_types) == (len(built), {})
        yield name, built
    finally:
        assert tools("DELETE", f"/_data_stream/{name}").status == 200, (
            f"delete the test stream {name} by hand"
        )


def searcher(tools: EsCall, stream: str, requests: list[Mapping[str, Any]]) -> lost_demand.Search:
    def search(body: Mapping[str, Any]) -> Mapping[str, Any]:
        requests.append(body)
        response = tools("POST", f"/{stream}/_search", body)
        assert response.status == 200, response.body
        return response.body

    return search


def stock_of(ids: list[int]) -> dict[int, float]:
    return {i: STOCK[i] for i in ids if i in STOCK}


def test_the_cluster_gives_the_known_signals(tools: EsCall, loaded: tuple[str, list[dict[str, Any]]]) -> None:
    stream, built = loaded
    requests: list[Mapping[str, Any]] = []

    detection = lost_demand.detect(searcher(tools, stream, requests), stock_of, BY_HAND, end=END)

    assert [(s.kind, s.key, s.value, s.sessions, s.trend) for s in detection.signals] == [
        (lost_demand.ZERO_RESULT, "blue teapot", 3, 2, "up"),
        (lost_demand.UNSATISFIED, "oak shelf", 5, 2, "up"),
        (lost_demand.OUT_OF_STOCK, "101", 15, 2, "up"),
    ]
    in_memory = lost_demand.detect(FakeEventIndex(built).search, stock_of, BY_HAND, end=END)
    assert detection.signals == in_memory.signals
    assert detection.scanned == in_memory.scanned
    assert len(requests) == 10  # 5 aggregations x 2 windows, one page each


def test_composite_paging_on_the_cluster(tools: EsCall, loaded: tuple[str, list[dict[str, Any]]]) -> None:
    stream, built = loaded
    window = lost_demand.Window.ending(END, 7)
    filters = lost_demand.counted_events(window, "search")
    sources = [{"q": {"terms": {"field": "search.query_normalized"}}}]
    requests: list[Mapping[str, Any]] = []

    small = list(
        lost_demand.composite_buckets(searcher(tools, stream, requests), filters, sources, page_size=2)
    )
    whole = list(lost_demand.composite_buckets(FakeEventIndex(built).search, filters, sources))

    assert [b["key"] for b in small] == [b["key"] for b in whole]
    assert len(requests) > 2
