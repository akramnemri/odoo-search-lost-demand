"""The event rules on the running Elasticsearch (Task 4.1): `uv run shop test events`.

Marked `es`: left out of the normal pytest run. Every test writes to a throwaway stream
`shop-events-test-<id>`, covered by the installed template like the real one, and deletes it. The real
stream is never written to: the only write requests sent to it are expected to be refused.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import REPO_ROOT

from shoptools import events
from shoptools.events import EsCall, Event

pytestmark = pytest.mark.es


@pytest.fixture(scope="module")
def tools() -> EsCall:
    return events.es_caller("shop_tools", events.password_of(REPO_ROOT, "SHOP_TOOLS_ES_PASSWORD"))


@pytest.fixture(scope="module")
def odoo_app() -> EsCall:
    return events.es_caller("odoo_app", events.password_of(REPO_ROOT, "ODOO_APP_ES_PASSWORD"))


@pytest.fixture(scope="module")
def stream(tools: EsCall) -> Iterator[str]:
    name = f"{events.STREAM}-test-{uuid.uuid4().hex[:12]}"
    yield name
    assert tools("DELETE", f"/_data_stream/{name}").status == 200, f"delete the test stream {name} by hand"


def outcome(tools: EsCall, stream: str, event: Event) -> tuple[int, str]:
    [item] = events.bulk_create(tools, stream, [event])
    return item["status"], error_text(item.get("error", {}))


def error_text(error: dict[str, Any]) -> str:
    """Every type and reason of the answer, causes included."""
    parts = [f"{error.get('type', '')}: {error.get('reason', '')}"]
    if "caused_by" in error:
        parts.append(error_text(error["caused_by"]))
    return " | ".join(parts)


def stored(tools: EsCall, stream: str, event: Event) -> list[dict[str, Any]]:
    query = {"query": {"term": {"event.id": event["event"]["id"]}}}
    return tools("POST", f"/{stream}/_search", query).body["hits"]["hits"]


@pytest.mark.parametrize("event_type", events.EVENT_TYPES)
def test_every_event_type_is_accepted_and_stamped(tools: EsCall, stream: str, event_type: str) -> None:
    event = events.sample_event(event_type)
    assert outcome(tools, stream, event)[0] == 201

    [hit] = stored(tools, stream, event)
    ingested = datetime.fromisoformat(hit["_source"]["event"].pop("ingested"))
    # Host and container clocks may differ a little; the stamp is of this run.
    assert abs((ingested - datetime.fromisoformat(event["@timestamp"])).total_seconds()) < 60
    assert hit["_source"] == event
    assert hit["_id"] == event["event"]["id"]


def test_a_rees46_event_is_accepted(tools: EsCall, stream: str) -> None:
    assert outcome(tools, stream, events.sample_rees46_event())[0] == 201


def test_mapped_rees46_rows_are_accepted_as_sent(tools: EsCall, stream: str, tmp_path: Path) -> None:
    """Task 7.2: every type the reader maps passes the strict mapping and the ingest rules unchanged."""
    from test_data_rees46_reader import ROWS, archive_of, read

    mapped = [item.event for item in read(archive_of(tmp_path, ROWS))]
    assert {event["event"]["type"] for event in mapped} == {
        "product_view",
        "add_to_cart",
        "remove_from_cart",
        "purchase",
    }

    items = events.bulk_create(tools, stream, mapped)
    assert [(item["status"], error_text(item.get("error", {}))) for item in items] == [(201, ": ")] * len(
        mapped
    )
    for event in mapped:
        [hit] = stored(tools, stream, event)
        hit["_source"]["event"].pop("ingested")
        assert hit["_source"] == event


def test_replay_stop_and_resume_store_each_row_once(tools: EsCall, tmp_path: Path) -> None:
    """Task 7.3: the replay engine, stopped after its first request and resumed, on a stream of its own
    (the module's stream already holds the fixture rows). A resume from a checkpoint that stayed behind
    (a crash) gets 409 for the rows already stored and stores nothing twice."""
    from test_data_rees46_reader import ROWS, archive_of, read

    from shoptools import replay

    name = f"{events.STREAM}-test-{uuid.uuid4().hex[:12]}"
    archive = archive_of(tmp_path, ROWS)

    def rows(start_row: int = 0) -> list:
        return [("2019-Oct.csv", item) for item in read(archive, run_id="replay-es", start_row=start_row)]

    def send(batch):  # waits for a refresh, so the count below sees every stored event
        return events.bulk_create(tools, name, batch, refresh="wait_for")

    def engine(point: replay.Checkpoint, flag: replay.StopFlag, origin=None) -> replay.Engine:
        return replay.Engine(
            send=send,
            checkpoint=point,
            save=lambda *_: None,
            refused=lambda record: pytest.fail(f"refused: {record}"),
            write=lambda _: None,
            stop=flag,
            sleep=lambda _: None,
            origin=origin,
        )

    point = replay.Checkpoint(
        "replay-es", "2019-10-01T00:00:00+00:00", "2019-10-04T00:00:00+00:00", 1e9, None, 2
    )
    try:
        flag = replay.StopFlag()
        first = engine(point, flag)
        first.send = lambda batch: (flag.request(), send(batch))[1]  # Ctrl+C during the first request
        assert first.run(rows()) is False
        assert (point.row, point.counts.stored) == (2, 2)

        assert engine(point, replay.StopFlag()).run(rows(point.row)) is True
        assert (point.counts.stored, point.counts.duplicates) == (6, 0)

        again = replay.Checkpoint("replay-es", point.start, point.end, 1e9, None, 2, "2019-Oct.csv", 2)
        assert engine(again, replay.StopFlag()).run(rows(2)) is True
        assert (again.counts.stored, again.counts.duplicates) == (0, 4)

        assert tools("POST", f"/{name}/_count", {}).body["count"] == 6
        found = tools("POST", f"/{name}/_search", {"size": 10, "query": {"match_all": {}}}).body["hits"][
            "hits"
        ]
        assert {hit["_source"]["labels"]["run_id"] for hit in found} == {"replay-es"}
    finally:
        tools("DELETE", f"/_data_stream/{name}")


def test_the_pipeline_replaces_a_client_ingested_time(tools: EsCall, stream: str) -> None:
    event = events.sample_event("search")
    event["event"]["ingested"] = "2001-01-01T00:00:00Z"
    assert outcome(tools, stream, event)[0] == 201
    [hit] = stored(tools, stream, event)
    assert not hit["_source"]["event"]["ingested"].startswith("2001")


@pytest.mark.parametrize(
    ("place", "field", "value"),
    [
        ((), "unknown", "x"),
        ((), "user_id", "42"),
        (("session",), "ip", "192.0.2.1"),
        (("search",), "email", "someone"),
        (("search", "filters"), "size", "L"),
        (("event",), "user_agent", "x"),
    ],
)
def test_an_unknown_or_personal_field_is_refused(
    tools: EsCall, stream: str, place: tuple[str, ...], field: str, value: str
) -> None:
    event = events.sample_event("search")
    target = event
    for key in place:
        target = target[key]
    target[field] = value
    status, error = outcome(tools, stream, event)
    assert status == 400
    assert "strict_dynamic_mapping_exception" in error
    assert stored(tools, stream, event) == []


@pytest.mark.parametrize(
    ("place", "value"),
    [
        (("search", "result_count"), "12"),
        (("search", "page"), 1.5),
        (("search", "took_ms"), "fast"),
        (("search", "filters", "in_stock_only"), "maybe"),
        (("@timestamp",), "yesterday"),
        (("@timestamp",), 1_760_000_000_000),
    ],
)
def test_a_wrong_type_is_refused(tools: EsCall, stream: str, place: tuple[str, ...], value: Any) -> None:
    event = events.sample_event("search")
    target = event
    for key in place[:-1]:
        target = target[key]
    target[place[-1]] = value
    status, error = outcome(tools, stream, event)
    assert status == 400, error
    assert stored(tools, stream, event) == []


@pytest.mark.parametrize(
    "place",
    [("@timestamp",), ("event", "type"), ("source",), ("traffic",), ("session", "id"), ("session",)],
)
@pytest.mark.parametrize("value", [None, "", "absent"])
def test_a_missing_required_field_is_refused(
    tools: EsCall, stream: str, place: tuple[str, ...], value: str | None
) -> None:
    event = events.sample_event("search")
    target = event
    for key in place[:-1]:
        target = target[key]
    if value == "absent":
        del target[place[-1]]
    else:
        target[place[-1]] = value
    status, error = outcome(tools, stream, event)
    assert status == 400, error
    assert stored(tools, stream, event) == []


@pytest.mark.parametrize(
    ("place", "message"),
    [
        (("event", "type"), "unknown event.type"),
        (("source",), "unknown source"),
        (("traffic",), "unknown traffic"),
    ],
)
def test_an_unknown_value_is_refused_without_repeating_it(
    tools: EsCall, stream: str, place: tuple[str, ...], message: str
) -> None:
    event = events.sample_event("search")
    target = event
    for key in place[:-1]:
        target = target[key]
    target[place[-1]] = "someone@example.test"
    status, error = outcome(tools, stream, event)
    assert status == 400
    assert message in error
    assert "example.test" not in error


def test_dotted_field_names_are_refused(tools: EsCall, stream: str) -> None:
    event = events.sample_event("search")
    event["session.id"] = event.pop("session")["id"]
    status, error = outcome(tools, stream, event)
    assert status == 400
    assert "required field" in error


def test_the_document_id_must_be_the_event_id(tools: EsCall, stream: str) -> None:
    event = events.sample_event("search")
    response = tools("PUT", f"/{stream}/_create/{uuid.uuid4()}", event)
    assert response.status == 400
    response = tools("POST", f"/{stream}/_doc", event)
    assert response.status == 400, "an id made by Elasticsearch is refused too"


def test_a_retry_of_the_same_event_is_refused_and_not_stored_twice(tools: EsCall, stream: str) -> None:
    event = events.sample_event("purchase")
    assert outcome(tools, stream, event)[0] == 201
    status, error = outcome(tools, stream, event)
    assert status == 409
    assert "version_conflict" in error
    assert len(stored(tools, stream, event)) == 1


def test_one_bad_event_does_not_stop_the_others(tools: EsCall, stream: str) -> None:
    good, bad, last = (events.sample_event("search") for _ in range(3))
    bad["unknown"] = "x"
    statuses = [item["status"] for item in events.bulk_create(tools, stream, [good, bad, last])]
    assert statuses == [201, 400, 201]


def test_a_request_cannot_skip_the_rules(tools: EsCall, stream: str) -> None:
    event = events.sample_event("search")
    event["traffic"] = "robot"
    path = f"/{stream}/_create/{event['event']['id']}?pipeline=_none"
    assert tools("PUT", path, event).status == 400


def test_the_installed_definition_is_the_repository_one(tools: EsCall, stream: str) -> None:
    for name in (stream, events.STREAM):
        [info] = tools("GET", f"/_data_stream/{name}").body["data_streams"]
        assert info["template"] == events.TEMPLATE
        assert info["ilm_policy"] == events.POLICY
        assert info["prefer_ilm"] is True
        assert info.get("failure_store", {}).get("enabled", False) is False

        write_index = info["indices"][-1]["index_name"]
        answer = tools("GET", f"/{name}").body[write_index]
        expected = events.load_definition(REPO_ROOT, "index-template")["template"]["mappings"]
        assert leaves(answer["mappings"]["properties"]) == leaves(expected["properties"])
        assert answer["mappings"]["dynamic"] == "strict"
        assert answer["mappings"]["_meta"] == expected["_meta"]
        settings = answer["settings"]["index"]
        assert settings["final_pipeline"] == events.PIPELINE
        assert settings["number_of_replicas"] == "0"
        assert settings["refresh_interval"] == "1s"


def leaves(properties: dict[str, Any], prefix: str = "") -> dict[str, str]:
    found = {}
    for name, field in properties.items():
        if "properties" in field:
            found |= leaves(field["properties"], f"{prefix}{name}.")
        else:
            found[prefix + name] = field["type"]
    return found


@pytest.mark.parametrize("user", ["tools", "odoo_app"])
def test_events_are_append_only(request: pytest.FixtureRequest, user: str) -> None:
    call: EsCall = request.getfixturevalue(user)
    missing = uuid.uuid4()
    [info] = call("GET", f"/_data_stream/{events.STREAM}").body["data_streams"]
    write_index = info["indices"][-1]["index_name"]
    for method, path, body in (
        ("DELETE", f"/{write_index}/_doc/{missing}", None),
        ("POST", f"/{write_index}/_update/{missing}", {"doc": {"source": "shop"}}),
        ("POST", f"/{events.STREAM}/_delete_by_query", {"query": {"term": {"event.id": str(missing)}}}),
        ("POST", f"/{events.STREAM}/_rollover", None),
    ):
        assert call(method, path, body).status == 403, f"{method} {path}"
    # Asked, not tried: if a role were too wide, trying these would destroy the stream.
    wanted = {
        "index": [
            {
                "names": [events.STREAM],
                "privileges": ["create_doc", "read", "index", "write", "delete", "delete_index", "manage"],
            }
        ]
    }
    held = call("POST", "/_security/user/_has_privileges", wanted).body["index"][events.STREAM]
    assert held == {
        "create_doc": True,
        "read": True,
        "index": False,
        "write": False,
        "delete": False,
        "delete_index": False,
        "manage": False,
    }


def test_the_shop_user_cannot_create_test_streams(odoo_app: EsCall) -> None:
    name = f"{events.STREAM}-test-{uuid.uuid4().hex[:12]}"
    [item] = events.bulk_create(odoo_app, name, [events.sample_event("search")])
    assert item["status"] == 403


def test_the_data_view_pattern_excludes_test_streams(stream: str) -> None:
    template = events.load_definition(REPO_ROOT, "index-template")
    assert template["index_patterns"] == [events.STREAM, f"{events.STREAM}-test-*"]
    assert stream.startswith(f"{events.STREAM}-test-")
