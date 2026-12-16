"""Host tests of the module's event services (Task 4.3): services/events.py and services/event_sender.py of
addons/website_sale_lost_demand. Query normalization, masks, click parameters, traffic tagging, the event
builders, and how the sender judges a bulk answer."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import pytest

from services import event_sender, events
from services.event_sender import BulkOutcome, read_items, send_events
from services.events import (
    KEY_HEADER,
    RUN_HEADER,
    TRAFFIC_HEADER,
    Origin,
    ProductFacts,
    SearchFilters,
    mask_query,
    normalize_query,
    parse_click,
    request_origin,
    stored_query,
)
from services.product_index import ProductValues
from shoptools.data import normalize as tools_normalize

KEY = "load-test-key-0123456789"  # pragma: allowlist secret
SECRET = "event-hash-secret-0123456789"  # pragma: allowlist secret
SID = "0b7e7c0a-6a8e-4a6e-9a4f-3c3c1c0f5d11"
ORIGIN = Origin(session_id="a" * 64)
MOMENT = datetime(2026, 12, 2, 10, 30, 0, 123456, tzinfo=UTC)

NORMALIZATION = [
    ("Running Shoes", "running shoes"),
    ("  RUNNING   shoes  ", "running shoes"),
    ("-- . shoes!", "shoes"),
    ("“Nike” Air?", "nike” air"),  # only punctuation at the edges goes; inside stays
    ("Ｗｉｎｄｅｘ", "windex"),  # full-width letters (NFKC)
    ("STRASSE straße", "strasse strasse"),  # case-fold
    ("ﬁlter", "filter"),  # ligature (NFKC)
    ("c++", "c++"),  # symbols are not punctuation
    ("$20 gift", "$20 gift"),
    ("<email> help", "<email> help"),  # masks keep their brackets
    ("call <phone>", "call <phone>"),
    ("...", ""),
    ("", ""),
]


@pytest.mark.parametrize(("raw", "expected"), NORMALIZATION)
def test_normalization_follows_04_8_1(raw: str, expected: str) -> None:
    assert normalize_query(raw) == expected


@pytest.mark.parametrize(("raw", "_expected"), NORMALIZATION)
def test_module_and_tools_normalize_the_same_way(raw: str, _expected: str) -> None:
    # The module keeps a copy of the tools' rule (it cannot import shoptools): change both or neither.
    assert normalize_query(raw) == tools_normalize.normalize_query(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("shoes for ann.lee+shop@example.co.uk please", "shoes for <email> please"),
        ("A@B.CO", "<email>"),
        ("call 555-123-4567", "call <phone>"),
        ("+33 6 12 34 56 78 charger", "<phone> charger"),
        ("(555) 123 4567", "<phone>"),
        ("barcode 4006381333931", "barcode <phone>"),  # 13 digits: masked, privacy before detail
        ("iphone 12 pro 256gb", "iphone 12 pro 256gb"),
        ("2x4 lumber 8 ft", "2x4 lumber 8 ft"),
        ("18650 battery 3000mah", "18650 battery 3000mah"),
        ("size 10.5 men", "size 10.5 men"),
        ("1234567890123456", "1234567890123456"),  # 16 digits: not a phone number
        ("no at sign here", "no at sign here"),
    ],
)
def test_emails_and_phone_numbers_are_masked(raw: str, expected: str) -> None:
    assert mask_query(raw) == expected


def test_stored_query_is_cleaned_masked_then_capped() -> None:
    assert stored_query("  red\x00 \t shoes​ ") == "red shoes"
    assert stored_query(None) == ""
    long = "a" * 195 + " bob@example.com"
    stored = stored_query(long)
    assert len(stored) <= events.MAX_QUERY_CHARS
    assert "@" not in stored and "example" not in stored  # masked before the cut: no half email


@pytest.mark.parametrize(
    ("sid", "pos", "expected"),
    [
        (SID, "1", (SID, 1)),
        (SID, "10000", (SID, 10000)),
        (SID, "0", None),
        (SID, "10001", None),
        (SID, "-3", None),
        (SID, "2.0", None),
        (SID, " 2", None),
        (SID, "٣", None),  # a non-ASCII digit
        (SID, None, None),
        (SID.upper(), "2", None),
        ("not-a-uuid", "2", None),
        (SID.replace("-", ""), "2", None),  # a UUID, but not as we write it
        ("{" + SID + "}", "2", None),
        (None, "2", None),
        (["x"], "2", None),
        (SID + "0" * 1000, "2", None),
    ],
)
def test_click_parameters_are_checked(sid: Any, pos: Any, expected: tuple[str, int] | None) -> None:
    assert parse_click(sid, pos) == expected


def test_no_secret_or_no_session_means_no_events() -> None:
    assert events.hash_secret({}) == ""
    assert events.hash_secret({events.HASH_SECRET: "short"}) == ""  # pragma: allowlist secret
    assert events.hash_secret({events.HASH_SECRET: f" {SECRET} "}) == SECRET  # pragma: allowlist secret
    assert request_origin({}, KEY, "", "session") is None
    assert request_origin({}, KEY, SECRET, "") is None


def test_the_session_is_an_hmac_never_the_session_itself() -> None:
    origin = request_origin({}, KEY, SECRET, "odoo-session-key")
    assert origin is not None
    assert re.fullmatch(r"[0-9a-f]{64}", origin.session_id)
    assert origin.session_id == events.hash_session(SECRET, "odoo-session-key")
    assert origin.session_id != events.hash_session("another-secret-0123456789", "odoo-session-key")
    assert "odoo-session-key" not in origin.session_id


@pytest.mark.parametrize(
    ("headers", "traffic", "run_id"),
    [
        ({}, "human", ""),
        ({TRAFFIC_HEADER: "virtual", RUN_HEADER: "r1"}, "human", ""),  # no key: ignored
        ({KEY_HEADER: "wrong-key-0123456789", TRAFFIC_HEADER: "probe"}, "human", ""),
        ({KEY_HEADER: KEY}, "eval", ""),  # keyed without traffic: never a shopper
        ({KEY_HEADER: KEY, TRAFFIC_HEADER: "virtual", RUN_HEADER: "locust-1"}, "virtual", "locust-1"),
        ({KEY_HEADER: KEY, TRAFFIC_HEADER: "probe"}, "probe", ""),
        ({KEY_HEADER: KEY, TRAFFIC_HEADER: "replay"}, "eval", ""),  # not a shop traffic
        ({KEY_HEADER: KEY, TRAFFIC_HEADER: "human"}, "eval", ""),
        ({KEY_HEADER: KEY, TRAFFIC_HEADER: "eval", RUN_HEADER: "bad run id!"}, "eval", ""),
        ({KEY_HEADER: KEY, TRAFFIC_HEADER: "eval", RUN_HEADER: "x" * 65}, "eval", ""),
    ],
)
def test_traffic_and_run_come_from_headers_only_with_the_key(
    headers: dict[str, str], traffic: str, run_id: str
) -> None:
    origin = request_origin(headers, KEY, SECRET, "session")
    assert origin is not None
    assert (origin.traffic, origin.run_id) == (traffic, run_id)


def test_without_a_configured_key_every_switch_is_ignored() -> None:
    origin = request_origin({KEY_HEADER: "", TRAFFIC_HEADER: "probe"}, "", SECRET, "session")
    assert origin is not None and origin.traffic == "human"


def test_search_event_has_the_04_7_fields() -> None:
    event = events.search_event(
        Origin("b" * 64, traffic="virtual", run_id="run-7"),
        search_id=SID,
        query="  Red SHOES!  ",
        result_count=42,
        page=2,
        engine="es_tuned_stock",
        took_ms=12,
        filters=SearchFilters(category_id=5, price_min=10.0),
        moment=MOMENT,
    )
    assert event is not None
    assert re.fullmatch(r"[0-9a-f-]{36}", event["event"].pop("id"))
    assert event == {
        "@timestamp": "2026-12-02T10:30:00.123Z",
        "event": {"type": "search"},
        "source": "shop",
        "traffic": "virtual",
        "labels": {"run_id": "run-7"},
        "session": {"id": "b" * 64},
        "search": {
            "id": SID,
            "query": "Red SHOES!",
            "query_normalized": "red shoes",
            "result_count": 42,
            "engine": "es_tuned_stock",
            "page": 2,
            "took_ms": 12,
            "filters": {"category_id": 5, "price_min": 10.0},
        },
    }


def test_a_fallback_search_has_no_took_and_an_empty_search_no_event() -> None:
    common: dict[str, Any] = {"search_id": SID, "result_count": 0, "page": 1, "engine": "odoo_fallback"}
    event = events.search_event(ORIGIN, query="lamp", took_ms=None, **common)
    assert event is not None
    assert "took_ms" not in event["search"] and "filters" not in event["search"]
    assert "labels" not in event
    assert events.search_event(ORIGIN, query="  \x00 ", **common) is None


def test_click_and_product_view_events() -> None:
    facts = ProductFacts(template_id=7, ref="B00X", category="Shoes", brand=None, price=19.99, in_stock=False)
    click = events.click_event(ORIGIN, search_id=SID, position=3, product=facts, moment=MOMENT)
    view = events.product_view_event(ORIGIN, product=ProductFacts(template_id=8), moment=MOMENT)
    assert click["event"]["type"] == "click"
    assert click["search"] == {"id": SID, "position": 3}
    assert click["product"] == {
        "id": "7",
        "ref": "B00X",
        "category": "Shoes",
        "price": 19.99,
        "in_stock": False,
    }
    assert view["event"]["type"] == "product_view"
    assert view["product"] == {"id": "8"}
    assert "search" not in view
    assert click["event"]["id"] != view["event"]["id"]


# --- cart and purchase (Task 4.4) ---


def test_cart_changes_compare_quantities_per_product() -> None:
    before = {1: 2.0, 2: 1.0, 3: 4.0, 4: 1.0}
    after = {1: 5.0, 3: 1.0, 4: 1.0, 5: 1.0}
    assert events.cart_changes(before, after) == [
        (1, "add_to_cart", 3),
        (2, "remove_from_cart", 1),
        (3, "remove_from_cart", 3),
        (5, "add_to_cart", 1),
    ]


def test_cart_changes_of_nothing_or_less_than_a_unit_are_none() -> None:
    assert events.cart_changes({}, {}) == []
    assert events.cart_changes({1: 2.0}, {1: 2.0}) == []
    assert events.cart_changes({1: 2.0}, {1: 2.4}) == []  # rounds to 0
    assert events.cart_changes({}, {1: 0.6}) == [(1, "add_to_cart", 1)]


def test_cart_events() -> None:
    added = events.cart_event(
        ORIGIN, event_type="add_to_cart", quantity=2, product=ProductFacts(7), moment=MOMENT
    )
    removed = events.cart_event(
        Origin("b" * 64, traffic="virtual", run_id="run-1"),
        event_type="remove_from_cart",
        quantity=1,
        product=ProductFacts(8),
    )
    assert added == {
        "@timestamp": "2026-12-02T10:30:00.123Z",
        "event": {"id": added["event"]["id"], "type": "add_to_cart"},
        "source": "shop",
        "traffic": "human",
        "session": {"id": "a" * 64},
        "product": {"id": "7"},
        "cart": {"quantity": 2},
    }
    assert removed["event"]["type"] == "remove_from_cart"
    assert (removed["traffic"], removed["labels"]) == ("virtual", {"run_id": "run-1"})
    assert removed["cart"] == {"quantity": 1}


@pytest.mark.parametrize(
    ("event_type", "quantity"),
    [
        ("purchase", 1),
        ("click", 1),
        ("add_to_cart", 0),
        ("add_to_cart", -1),
        ("add_to_cart", 1.5),
        ("add_to_cart", True),
    ],
)
def test_a_cart_event_needs_a_cart_type_and_a_positive_whole_quantity(event_type: str, quantity: Any) -> None:
    with pytest.raises(ValueError):
        events.cart_event(ORIGIN, event_type=event_type, quantity=quantity, product=ProductFacts(7))


def test_an_add_to_cart_can_carry_the_search_id() -> None:
    added = events.cart_event(
        ORIGIN, event_type="add_to_cart", quantity=1, product=ProductFacts(7), search_id=SID, moment=MOMENT
    )
    plain = events.cart_event(ORIGIN, event_type="add_to_cart", quantity=1, product=ProductFacts(7))
    assert added["search"] == {"id": SID}
    assert "search" not in plain


@pytest.mark.parametrize(
    ("event_type", "search_id"),
    [
        ("remove_from_cart", SID),  # only an add comes from a search
        ("add_to_cart", SID.upper()),
        ("add_to_cart", SID.replace("-", "")),
        ("add_to_cart", "not-a-uuid"),
        ("add_to_cart", ""),
    ],
)
def test_a_cart_search_id_is_a_uuid_on_an_add_only(event_type: str, search_id: str) -> None:
    with pytest.raises(ValueError):
        events.cart_event(
            ORIGIN, event_type=event_type, quantity=1, product=ProductFacts(7), search_id=search_id
        )


SID2 = "1c8f8d1b-7b9f-4b7f-8b5a-4d4d2d1f6e22"


def test_a_clicked_search_is_remembered_per_product_newest_last() -> None:
    remembered = events.remember_clicked_search(None, 7, SID)
    remembered = events.remember_clicked_search(remembered, 8, SID)
    remembered = events.remember_clicked_search(remembered, 7, SID2)  # replaces product 7's pair
    assert remembered == [[8, SID], [7, SID2]]
    assert events.clicked_search(remembered, 7) == SID2
    assert events.clicked_search(remembered, 8) == SID
    assert events.clicked_search(remembered, 9) is None
    assert events.clicked_search(None, 7) is None


def test_remembered_searches_are_bounded_oldest_dropped() -> None:
    remembered = None
    limit = events.MAX_REMEMBERED_SEARCHES
    for template_id in range(1, limit + 6):
        remembered = events.remember_clicked_search(remembered, template_id, SID)
    assert len(remembered) == limit
    assert [pair[0] for pair in remembered] == list(range(6, limit + 6))
    assert events.clicked_search(remembered, 5) is None


@pytest.mark.parametrize(
    "stored",
    [
        "not a list",
        {"7": SID},
        [[7]],
        [[7, SID, 1]],
        [["7", SID]],  # template IDs stay integers through JSON; a string is not ours
        [[True, SID]],
        [[7, "not-a-uuid"]],
        [[7, SID.upper()]],
        [None, 3, "x"],
    ],
)
def test_a_malformed_session_value_is_ignored_never_raised(stored: Any) -> None:
    assert events.clicked_search(stored, 7) is None
    assert events.remember_clicked_search(stored, 8, SID) == [[8, SID]]


def test_remembering_needs_a_uuid_search_id() -> None:
    with pytest.raises(ValueError):
        events.remember_clicked_search(None, 7, "not-a-uuid")


def test_purchase_event() -> None:
    facts = ProductFacts(template_id=7, ref="B00X", category="Shoes", price=19.99, in_stock=True)
    event = events.purchase_event(
        ORIGIN, order_ref="S00012", line_amount=39.98000001, product=facts, moment=MOMENT
    )
    assert event["event"]["type"] == "purchase"
    assert event["order"] == {"id": "S00012", "line_amount": 39.98}
    assert event["product"] == {
        "id": "7",
        "ref": "B00X",
        "category": "Shoes",
        "price": 19.99,
        "in_stock": True,
    }
    assert "cart" not in event and "search" not in event


@pytest.mark.parametrize("order_ref", ["", "   ", None])
def test_a_purchase_event_needs_the_order_reference(order_ref: Any) -> None:
    with pytest.raises(ValueError):
        events.purchase_event(ORIGIN, order_ref=order_ref, line_amount=1.0, product=ProductFacts(7))


def test_product_facts_come_from_the_index_values() -> None:
    values = ProductValues(
        template_id=7,
        name="Teapot",
        ref="B00X",
        brand="Acme",
        categories=[(3, "Kitchen"), (9, "Gifts")],
        price=12.5,
        free_qty=0.0,
        is_storable=True,
    )
    facts = events.product_facts(values)
    assert facts == ProductFacts(7, ref="B00X", category="Kitchen", brand="Acme", price=12.5, in_stock=False)
    assert events.product_facts(values, "Gifts").category == "Gifts"
    assert events.with_category(facts, "Gifts").category == "Gifts"
    assert events.with_category(facts, None) == facts
    # A product that does not track stock is never sold out; no category: none.
    loose = events.product_facts(ProductValues(template_id=8, name="Gift card", is_storable=False))
    assert (loose.in_stock, loose.category) == (True, None)


# --- the sender ---


class FakeClient:
    def __init__(self, statuses: list[int]) -> None:
        self.statuses = statuses
        self.calls: list[dict[str, Any]] = []

    def bulk(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        items = []
        for status in self.statuses:
            item: dict[str, Any] = {"status": status}
            if status >= 300:
                item["error"] = {"type": f"type_{status}", "reason": "the shopper typed bob@example.com"}
            items.append({"create": item})
        return {"items": items}


def sample(number: int) -> dict[str, Any]:
    return {"event": {"id": f"id-{number}", "type": "probe"}}


def test_events_are_sent_with_create_and_their_own_id() -> None:
    client = FakeClient([201, 201])
    outcome = send_events(client, [sample(1), sample(2)])
    [call] = client.calls
    assert call["index"] == event_sender.STREAM == "shop-events"
    assert call["require_data_stream"] is True
    assert call["operations"] == [
        {"create": {"_id": "id-1"}},
        sample(1),
        {"create": {"_id": "id-2"}},
        sample(2),
    ]
    assert outcome.delivered == [0, 1]
    assert send_events(client, []) == BulkOutcome()
    assert len(client.calls) == 1  # nothing to send: no request


def test_each_item_is_judged_on_its_own() -> None:
    statuses = [201, 409, 400, 429, 500, 503, 403, 200]
    outcome = send_events(FakeClient(statuses), [sample(n) for n in range(len(statuses))])
    assert outcome.delivered == [0, 7]
    assert outcome.duplicates == [1]
    assert outcome.refused == [2]
    assert outcome.retry == [3, 4, 5, 6]  # 403: a configuration problem, never dropped by the sender
    assert outcome.settled == [0, 1, 2, 7]
    assert outcome.error_types == {
        "400 type_400": 1,
        "429 type_429": 1,
        "500 type_500": 1,
        "503 type_503": 1,
        "403 type_403": 1,
    }
    assert "bob" not in repr(outcome)  # the reason is never kept


@pytest.mark.parametrize("answer", [{}, {"items": "x"}, {"items": [{}]}, []])
def test_an_answer_of_the_wrong_shape_retries_everything(answer: Any) -> None:
    outcome = read_items(answer, 2)
    assert outcome.retry == [0, 1]
    assert outcome.settled == []


def test_an_item_without_status_is_retried() -> None:
    outcome = read_items({"items": [{"create": {"status": 201}}, {"create": {}}, "odd"]}, 3)
    assert (outcome.delivered, outcome.retry) == ([0], [1, 2])
