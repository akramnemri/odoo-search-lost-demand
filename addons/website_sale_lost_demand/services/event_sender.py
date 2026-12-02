"""Send shop events to the `shop-events` data stream in one bulk request (Task 4.3, ADR-008).

Pure Python, no `odoo` import: the flush job (models/event_outbox.py) reads the outbox and calls
`send_events()` with the raw client; tests use a fake client, and `uv run shop test events` the real stream
through a small adapter.

- `create` with `_id` = `event.id` and `require_data_stream=true`: a retry of an event already stored is
  refused (409) instead of stored twice, and a write can never create a plain index called `shop-events`.
- Each item is judged on its own (a bulk request answers 200 while some items failed):
  2xx delivered; 409 already stored; 400 refused for good (bad field, type or value) — all three are final
  and never retried. 429 and 5xx are retried later; any other status (401, 403, 404: a configuration
  problem) is retried too, so a fixable mistake never drops events (the outbox retention still applies).
- Elasticsearch's error `reason` can repeat a value of the event (what a shopper typed): only the error
  `type` is kept, never the reason.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

STREAM = "shop-events"


@dataclass
class BulkOutcome:
    """Positions (in the list sent) by what happened to them."""

    delivered: list[int] = field(default_factory=list)
    duplicates: list[int] = field(default_factory=list)
    refused: list[int] = field(default_factory=list)
    retry: list[int] = field(default_factory=list)
    error_types: dict[str, int] = field(default_factory=dict)  # refused and retried items, by error type

    @property
    def settled(self) -> list[int]:
        """Final outcomes: the outbox row can go."""
        return sorted(self.delivered + self.duplicates + self.refused)


def bulk_operations(events: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    operations: list[Mapping[str, Any]] = []
    for event in events:
        operations.append({"create": {"_id": event["event"]["id"]}})
        operations.append(event)
    return operations


def read_items(answer: Mapping[str, Any], count: int) -> BulkOutcome:
    """Judge each item of a bulk answer. An answer of the wrong shape retries every event."""
    outcome = BulkOutcome()
    items = answer.get("items") if isinstance(answer, Mapping) else None
    if not isinstance(items, list) or len(items) != count:
        outcome.retry = list(range(count))
        outcome.error_types["malformed_answer"] = count
        return outcome
    for position, item in enumerate(items):
        result = item.get("create", {}) if isinstance(item, Mapping) else {}
        status = result.get("status") if isinstance(result, Mapping) else None
        if not isinstance(status, int):
            outcome.retry.append(position)
            _count(outcome, "malformed_item")
        elif 200 <= status < 300:
            outcome.delivered.append(position)
        elif status == 409:
            outcome.duplicates.append(position)
        else:
            (outcome.refused if status == 400 else outcome.retry).append(position)
            error = result.get("error")
            kind = error.get("type") if isinstance(error, Mapping) else None
            _count(outcome, f"{status} {kind if isinstance(kind, str) else 'unknown'}")
    return outcome


def _count(outcome: BulkOutcome, key: str) -> None:
    outcome.error_types[key] = outcome.error_types.get(key, 0) + 1


def send_events(client: Any, events: Sequence[Mapping[str, Any]], stream: str = STREAM) -> BulkOutcome:
    """One bulk request. Raises the client's error when the request fails as a whole (nothing is settled)."""
    if not events:
        return BulkOutcome()
    response = client.bulk(index=stream, operations=bulk_operations(events), require_data_stream=True)
    answer = getattr(response, "body", response)  # ObjectApiResponse in production, a dict in tests
    return read_items(answer if isinstance(answer, Mapping) else {}, len(events))
