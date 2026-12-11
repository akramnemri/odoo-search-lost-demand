"""The queries of the Task 4.8 dashboards on the running Elasticsearch: `uv run shop test events`.

Marked `es`. Events go to a throwaway stream `shop-events-test-<id>` (deleted at the end), never to the
real one.
- The ordered funnel (Vega panel): a scripted_metric in Painless, checked on crafted sessions with a
  known answer.
- The Canvas wall screen: every ES|QL query of the workpad runs (pointed at the throwaway stream).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import REPO_ROOT

from shoptools import events, kibana_canvas, kibana_dashboards
from shoptools.events import EsCall, Event

pytestmark = pytest.mark.es

START = datetime.now(UTC) - timedelta(hours=1)

# session -> traffic and its funnel events, in seconds after START. Expected steps reached, in order:
SESSIONS: dict[str, tuple[str, list[tuple[int, str]]]] = {
    "full path": ("human", [(0, "search"), (10, "click"), (20, "add_to_cart"), (30, "purchase")]),
    "click before search": ("human", [(0, "click"), (10, "search")]),  # step 1 only
    "skips the click": ("human", [(0, "search"), (10, "add_to_cart"), (20, "purchase")]),  # step 1 only
    "two clicks then cart": ("human", [(0, "search"), (5, "click"), (6, "click"), (9, "add_to_cart")]),  # 3
    "buys without search": ("human", [(0, "purchase")]),  # nothing
    "same millisecond": ("human", [(0, "click"), (0, "search")]),  # search ranks first: steps 1-2
    "virtual shopper": ("virtual", [(0, "search"), (3, "click")]),  # steps 1-2
}
EXPECTED = {"human": [5, 3, 2, 1], "virtual": [1, 1, 0, 0]}


@pytest.fixture(scope="module")
def tools() -> EsCall:
    return events.es_caller("shop_tools", events.password_of(REPO_ROOT, "SHOP_TOOLS_ES_PASSWORD"))


@pytest.fixture(scope="module")
def stream(tools: EsCall) -> Iterator[str]:
    name = f"{events.STREAM}-test-{uuid.uuid4().hex[:12]}"
    crafted: list[Event] = []
    for session, (traffic, steps) in SESSIONS.items():
        for seconds, event_type in steps:
            event = events.sample_event(event_type, traffic=traffic, now=START + timedelta(seconds=seconds))
            event["session"]["id"] = hashlib.sha256(session.encode()).hexdigest()
            crafted.append(event)
    outcomes = events.bulk_create(tools, name, crafted)
    assert [item["status"] for item in outcomes] == [201] * len(crafted)
    yield name
    assert tools("DELETE", f"/_data_stream/{name}").status == 200, f"delete the test stream {name} by hand"


def test_the_funnel_counts_a_step_only_after_the_step_before(tools: EsCall, stream: str) -> None:
    body = {"size": 0, "query": {"match_all": {}}, "aggs": kibana_dashboards.funnel_aggregation()}
    answer = tools("POST", f"/{stream}/_search", body)
    assert answer.status == 200, answer.body
    rows = answer.body["aggregations"]["funnel"]["value"]
    found: dict[str, list[int]] = {}
    for row in rows:
        found.setdefault(row["traffic"], [0, 0, 0, 0])[row["step"]] = row["sessions"]
    assert found == EXPECTED


def esql_queries() -> list[str]:
    """Every ES|QL query of the wall screen, as the workpad stores them."""
    workpad = kibana_canvas.workpad()
    queries = []
    for element in workpad["attributes"]["pages"][0]["elements"]:
        for quoted in re.findall(r'esql query=("(?:[^"\\]|\\.)*")', element["expression"]):
            queries.append(json.loads(quoted))  # a Canvas string literal escapes like JSON for \" and \\
    return queries


def test_the_wall_screen_has_its_queries() -> None:
    assert len(esql_queries()) == 9


@pytest.mark.parametrize("query", esql_queries())
def test_every_wall_screen_query_runs(tools: EsCall, stream: str, query: str) -> None:
    assert query.startswith("FROM shop-events | WHERE @timestamp > NOW() - ")
    answer = tools("POST", "/_query", {"query": query.replace("FROM shop-events", f"FROM {stream}", 1)})
    assert answer.status == 200, answer.body
    body: dict[str, Any] = answer.body
    assert body["columns"], query
