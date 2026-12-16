"""The module's events and sender on the running Elasticsearch (Tasks 4.3-4.4): `uv run shop test events`.

Marked `es`. The events are built by the module's own services (services/events.py) and sent by its own sender
(services/event_sender.py), through a small adapter that speaks HTTP like the real client, as `shop_tools`, to
a throwaway stream `shop-events-test-<id>` (same template, pipeline and rules as `shop-events`),
deleted at the end. Never the real stream: the module's user `odoo_app` cannot write to test streams, so the
module's Odoo tests use a fake stream (addons/website_sale_lost_demand/tests/test_events.py).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import pytest
from conftest import REPO_ROOT

from services import events as shop_events
from services.event_sender import send_events
from shoptools import events
from shoptools.events import EsCall, EventsError

pytestmark = pytest.mark.es

ORIGIN = shop_events.Origin(
    session_id=shop_events.hash_session("test-secret-0123456789", "session"), traffic="probe"
)
FACTS = shop_events.ProductFacts(
    template_id=7, ref="B00TEST", category="Shoes", brand="Acme", price=19.99, in_stock=True
)


class HttpBulkClient:
    """`bulk()` like the Elasticsearch client, over the tools' HTTP helper; `refresh=wait_for` so a test can
    read what it wrote (tests only, never in the module)."""

    def __init__(self, call: EsCall) -> None:
        self.call = call

    def bulk(self, index: str, operations: Sequence[Mapping[str, Any]], require_data_stream: bool) -> Any:
        body = "\n".join(json.dumps(line) for line in operations) + "\n"
        flag = "true" if require_data_stream else "false"
        response = self.call("POST", f"/{index}/_bulk?require_data_stream={flag}&refresh=wait_for", body)
        if response.status != 200:
            raise EventsError(f"bulk answered HTTP {response.status}")
        return response.body


@pytest.fixture(scope="module")
def tools() -> EsCall:
    return events.es_caller("shop_tools", events.password_of(REPO_ROOT, "SHOP_TOOLS_ES_PASSWORD"))


@pytest.fixture(scope="module")
def stream(tools: EsCall) -> Iterator[str]:
    name = f"{events.STREAM}-test-{uuid.uuid4().hex[:12]}"
    # The first write creates the stream from the template (shop_tools may, on test streams only).
    yield name
    assert tools("DELETE", f"/_data_stream/{name}").status == 200, f"delete the test stream {name} by hand"


def module_events() -> list[dict[str, Any]]:
    search_id = shop_events.new_id()
    search = shop_events.search_event(
        ORIGIN,
        search_id=search_id,
        query="Red shoes for bob@example.com",
        result_count=12,
        page=1,
        engine="es_tuned_stock",
        took_ms=8,
        filters=shop_events.SearchFilters(category_id=3, price_min=5.0, price_max=50.0),
    )
    fallback = shop_events.search_event(
        ORIGIN, search_id=shop_events.new_id(), query="lamp", result_count=0, page=2, engine="odoo_fallback"
    )
    assert search is not None and fallback is not None
    return [
        search,
        fallback,
        shop_events.click_event(ORIGIN, search_id=search_id, position=3, product=FACTS),
        shop_events.product_view_event(ORIGIN, product=shop_events.ProductFacts(template_id=8)),
        # Task 4.4
        shop_events.cart_event(ORIGIN, event_type="add_to_cart", quantity=2, product=FACTS),
        shop_events.cart_event(ORIGIN, event_type="remove_from_cart", quantity=1, product=FACTS),
        # Task 6.1a: an add reached from a search carries its ID
        shop_events.cart_event(
            ORIGIN, event_type="add_to_cart", quantity=1, product=FACTS, search_id=search_id
        ),
        shop_events.purchase_event(ORIGIN, order_ref="S00042", line_amount=39.98, product=FACTS),
    ]


def stored_ids(tools: EsCall, stream: str) -> list[str]:
    answer = tools("POST", f"/{stream}/_search", {"size": 100, "_source": ["event.id"]}).body
    return sorted(hit["_id"] for hit in answer["hits"]["hits"])


def test_every_event_the_module_builds_is_accepted(tools: EsCall, stream: str) -> None:
    built = module_events()

    outcome = send_events(HttpBulkClient(tools), built, stream)

    assert (outcome.delivered, outcome.error_types) == (list(range(len(built))), {})
    hits = tools("POST", f"/{stream}/_search", {"size": 100}).body["hits"]["hits"]
    by_id = {hit["_id"]: hit["_source"] for hit in hits}
    for event in built:
        source = by_id[event["event"]["id"]]
        source["event"].pop("ingested")
        assert source == event
    assert "example" not in json.dumps(by_id)


def test_events_wait_while_elasticsearch_is_down_then_arrive_once(tools: EsCall, stream: str) -> None:
    built = module_events()
    # Down: nothing answers on this port. The sender raises, so the outbox keeps every row.
    down = HttpBulkClient(events.es_caller("shop_tools", "unused", base_url="http://127.0.0.1:9"))
    with pytest.raises(EventsError):
        send_events(down, built, stream)

    first = send_events(HttpBulkClient(tools), built, stream)
    # A retry after a lost answer: the same events again are settled as duplicates, never stored twice.
    again = send_events(HttpBulkClient(tools), built, stream)

    every = list(range(len(built)))
    assert first.delivered == every
    assert (again.delivered, again.duplicates, again.settled) == ([], every, every)
    ids = [event["event"]["id"] for event in built]
    assert [i for i in stored_ids(tools, stream) if i in ids] == sorted(ids)


def test_a_bad_event_is_refused_for_good_and_its_neighbours_stored(tools: EsCall, stream: str) -> None:
    good, bad = module_events()[:2]
    bad["search"]["result_count"] = "12"  # a string: the strict mapping refuses it (no coercion)

    outcome = send_events(HttpBulkClient(tools), [good, bad], stream)

    assert (outcome.delivered, outcome.refused, outcome.retry) == ([0], [1], [])
    assert list(outcome.error_types) == ["400 document_parsing_exception"]
