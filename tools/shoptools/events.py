"""The event data stream as code (Task 4.1, docs/ai/04 §7): sample events and `uv run shop events sample`.

The stream, its mapping and its rules are the JSON files of elastic/events/, applied by `es-setup`. This
module only holds what the tools need around them: one valid sample event per type (used by the tests) and the
command that sends one sample search event as `shop_tools`, tagged `traffic = probe`.
"""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import stack
from shoptools.envfile import parse_env

STREAM = "shop-events"
TEMPLATE = "shop-events-template"
PIPELINE = "shop-events-ingest"
POLICY = "shop-events-policy"
DEFINITION_DIR = Path("elastic") / "events"
EVENT_TYPES = ("search", "click", "product_view", "add_to_cart", "remove_from_cart", "purchase", "probe")
TIMEOUT_SECONDS = 10.0

Event = dict[str, Any]


class EventsError(Exception):
    """A clear message for the user; the command prints it and exits 1."""


@dataclass(frozen=True)
class EsResponse:
    status: int
    body: Any


EsCall = Callable[..., EsResponse]


def load_definition(repo_root: Path, name: str) -> dict[str, Any]:
    return json.loads((repo_root / DEFINITION_DIR / f"{name}.json").read_text(encoding="utf-8"))


def definition_version(repo_root: Path) -> int:
    return template_version(load_definition(repo_root, "index-template"))


def template_version(template: Mapping[str, Any]) -> int:
    return int(template["template"]["mappings"]["_meta"]["definition_version"])


def password_of(repo_root: Path, key: str) -> str:
    env_file = repo_root / ".env"
    value = parse_env(env_file.read_text(encoding="utf-8")).get(key, "") if env_file.is_file() else ""
    if not value:
        raise EventsError(f".env has no {key}: run `uv run shop env init`")
    return value


def es_caller(
    user: str,
    password: str,
    base_url: str = stack.ELASTICSEARCH_URL,
    timeout: float = TIMEOUT_SECONDS,
) -> EsCall:
    """call(METHOD, path, body): an HTTP error is a response; no answer is an EventsError."""
    auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def call(method: str, path: str, body: Mapping[str, Any] | str | None = None) -> EsResponse:
        ndjson = isinstance(body, str)
        data = None if body is None else (body if isinstance(body, str) else json.dumps(body)).encode()
        request = urllib.request.Request(base_url + path, data=data, method=method)
        request.add_header("Authorization", auth)
        if data is not None:
            request.add_header("Content-Type", "application/x-ndjson" if ndjson else "application/json")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return EsResponse(response.status, _parse(response.read()))
        except urllib.error.HTTPError as error:
            return EsResponse(error.code, _parse(error.read()))
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise EventsError(f"Elasticsearch does not answer ({error}): `uv run shop up`") from error

    return call


def _parse(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return {}


def bulk_create(
    call: EsCall, stream: str, events: Sequence[Event], *, refresh: str | None = "wait_for"
) -> list[dict[str, Any]]:
    """Send events as the shop will (op_type create, `_id` = event.id); the outcome of each one, in order.

    A bulk request answers 200 while some events failed: callers look at each `status`. `refresh="wait_for"`
    (the default) answers once the events are searchable, which tests and probes need; the replay (Task 7.3)
    passes None: waiting for a refresh would add up to a second to every request.
    """
    lines = []
    for event in events:
        lines.append(json.dumps({"create": {"_id": event["event"]["id"]}}))
        lines.append(json.dumps(event))
    query = "require_data_stream=true" + (f"&refresh={refresh}" if refresh else "")
    response = call("POST", f"/{stream}/_bulk?{query}", "\n".join(lines) + "\n")
    if response.status != 200:
        raise EventsError(f"Elasticsearch refused the request (HTTP {response.status}): `uv run shop doctor`")
    return [item["create"] for item in response.body["items"]]


def sample_event(event_type: str, *, traffic: str = "probe", now: datetime | None = None) -> Event:
    """A valid shop event of one type. Every value is made up."""
    moment = (now or datetime.now(UTC)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    event: Event = {
        "@timestamp": moment,
        "event": {"id": str(uuid.uuid4()), "type": event_type},
        "source": "shop",
        "traffic": traffic,
        "labels": {"run_id": "sample"},
        "session": {"id": "0" * 64},
    }
    product = {
        "id": "4242",
        "ref": "B000SAMPLE",
        "category": "Sample category",
        "brand": "Sample brand",
        "price": 19.99,
        "in_stock": True,
    }
    if event_type in ("search", "probe"):
        event["search"] = {
            "id": str(uuid.uuid4()),
            "query": "Sample Query",
            "query_normalized": "sample query",
            "result_count": 0,
            "took_ms": 7,
            "engine": "es_tuned_stock",
            "page": 1,
        }
        if event_type == "search":
            event["search"]["filters"] = {
                "category_id": 3,
                "brand": "Sample brand",
                "price_min": 5.0,
                "price_max": 50.0,
                "in_stock_only": False,
            }
    elif event_type == "click":
        event["search"] = {"id": str(uuid.uuid4()), "position": 3}
        event["product"] = product
    elif event_type == "product_view":
        event["product"] = product
    elif event_type in ("add_to_cart", "remove_from_cart"):
        event["product"] = product
        event["cart"] = {"quantity": 2}
    elif event_type == "purchase":
        event["product"] = product
        event["order"] = {"id": "S00001", "line_amount": 39.98}
    else:
        raise ValueError(f"no sample for event type {event_type!r}")
    return event


def sample_rees46_event() -> Event:
    """An event as the REES46 replay (M7) will send it, after the mapping of 04 §7."""
    return {
        "@timestamp": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "event": {"id": uuid.uuid4().hex, "type": "product_view"},
        "source": "rees46",
        "traffic": "replay",
        "labels": {"run_id": "sample-replay"},
        "session": {"id": "1" * 64},
        "product": {
            "id": "1003461",
            "category": "electronics.smartphone",
            "brand": "sample",
            "price": 489.07,
        },
    }


def run_sample(
    repo_root: Path,
    write: Callable[[str], object] = sys.stdout.write,
    call: EsCall | None = None,
) -> int:
    """Send one sample search event to the real stream. It stays: only `elastic` may delete events."""
    try:
        call = call or es_caller("shop_tools", password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"))
        event = sample_event("search")
        [outcome] = bulk_create(call, STREAM, [event])
        if outcome["status"] != 201:
            reason = outcome.get("error", {}).get("reason", "unknown reason")
            raise EventsError(f"event refused (HTTP {outcome['status']}): {reason}")
        event_id = event["event"]["id"]
        found = call("POST", f"/{STREAM}/_search", {"query": {"term": {"event.id": event_id}}})
        hits = found.body.get("hits", {}).get("hits", []) if found.status == 200 else []
        if len(hits) != 1:
            raise EventsError(f"event accepted, but the search found it {len(hits)} times")
    except EventsError as error:
        write(f"shop events sample: {error}\n")
        return 1
    stored = hits[0]["_source"]
    write(
        f"Sample event stored in {STREAM} (traffic: probe)\n"
        f"  event.id        {event_id}\n"
        f"  @timestamp      {stored['@timestamp']}\n"
        f"  event.ingested  {stored['event']['ingested']}\n"
        f'In Kibana, Discover, data view "Shop events", search for: event.id : "{event_id}"\n'
    )
    return 0
