"""REES46 rows -> canonical events, streamed from the archive (Task 7.2, docs/ai/04 §7).

`iter_events` reads the CSV inside the zip Kaggle serves (Task 7.1) one block at a time
(`rees46.CSV_BLOCK_BYTES`), so memory stays bounded whatever the date range. It yields
`ReplayRow(row, event_time, event)`:

- `row`: 1-based data row in the file (the header is row 0); with the file name it makes `event.id`, and the
  replay (Task 7.3) resumes after a row with `start_row`. A zip cannot seek: rows before `start_row` or before
  `start` are still decompressed, then skipped.
- `event_time`: the file's own time (UTC, 2019). `@timestamp` carries it too; the replay replaces it with the
  shifted time (`now + (event_time - replay_start) / speed`).
- `event`: the canonical event, nested objects only, as the ingest pipeline wants it.

Mapping (04 §7, plus the supervisor's choices of 2026-12-17 for the fields 04 §7 leaves open):

- `event_type` view, cart, remove_from_cart, purchase -> `event.type` product_view, add_to_cart,
  remove_from_cart, purchase; any other type is skipped and counted, never sent.
- `product_id` -> `product.id` (string); `category_code`, or `category_id` when empty -> `product.category`;
  `brand` -> `product.brand` (absent when empty); `price` -> `product.price`.
- `user_session` -> `session.id`: HMAC-SHA256 with `EVENT_HASH_SECRET`, as the shop hashes its sessions.
- `user_id` is never read.
- Added: `source` rees46, `traffic` replay, `labels.run_id`, `event.id` = SHA-256 of file name and row (32 hex).
- Cart rows: `cart.quantity` 1 (one REES46 row is one unit).
- Purchase rows: `order.id` = `rees46-` + 16 hex of the session hash (REES46: the purchases of one session are
  one order); `order.line_amount` = `price`.

The rows must be sorted by `event_time` (the profile found 0 steps back in October): reading stops at the first
row at or after `end`, and a row earlier than the one before raises `Rees46Error` instead of silently ending
too soon.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from shoptools import events
from shoptools.data import rees46
from shoptools.data.manifest import ManifestError, read_manifest

READ_COLUMNS = (
    "event_time",
    "event_type",
    "product_id",
    "category_id",
    "category_code",
    "brand",
    "price",
    "user_session",
)  # never `user_id`
TYPE_MAP = {
    "view": "product_view",
    "cart": "add_to_cart",
    "remove_from_cart": "remove_from_cart",
    "purchase": "purchase",
}
CART_TYPES = ("add_to_cart", "remove_from_cart")
SOURCE = "rees46"
TRAFFIC = "replay"
ORDER_PREFIX = "rees46-"
SECRET_KEY = "EVENT_HASH_SECRET"  # pragma: allowlist secret (the .env key name, shared with the shop)


@dataclass(frozen=True, slots=True)
class ReplayRow:
    row: int
    event_time: datetime
    event: dict[str, Any]


@dataclass
class ReadStats:
    rows_read: int = 0  # data rows decompressed and parsed
    skipped_before: int = 0  # before `start` or at/under `start_row`
    unknown_types: Counter[str] = field(default_factory=Counter)
    events: int = 0  # yielded
    reached_end: bool = False  # stopped at the first row at or after `end`


def event_id(file_name: str, row: int) -> str:
    """Deterministic: the same row of the same file always gives the same ID (and document `_id`)."""
    return hashlib.sha256(f"{SOURCE}/{file_name}/{row}".encode()).hexdigest()[:32]


def session_hash(user_session: str, secret: str) -> str:
    """HMAC-SHA256 of the REES46 session with the shop's `EVENT_HASH_SECRET` (64 hex characters)."""
    return hmac.new(secret.encode("utf-8"), user_session.encode("utf-8"), hashlib.sha256).hexdigest()


def map_row(
    file_name: str,
    row: int,
    timestamp: str,
    event_type: str,
    product_id: str,
    category_id: str | None,
    category_code: str | None,
    brand: str | None,
    price: float | None,
    session: str,
    run_id: str,
) -> dict[str, Any]:
    """One REES46 row as a canonical event; `timestamp` ISO 8601 UTC, `event_type` mapped, `session` hashed."""
    product: dict[str, Any] = {"id": product_id, "category": category_code or category_id}
    if brand:
        product["brand"] = brand
    if price is not None:
        product["price"] = price
    event: dict[str, Any] = {
        "@timestamp": timestamp,
        "event": {"id": event_id(file_name, row), "type": event_type},
        "source": SOURCE,
        "traffic": TRAFFIC,
        "labels": {"run_id": run_id},
        "session": {"id": session},
        "product": product,
    }
    if event_type in CART_TYPES:
        event["cart"] = {"quantity": 1}
    elif event_type == "purchase":
        event["order"] = {"id": ORDER_PREFIX + session[:16]}
        if price is not None:
            event["order"]["line_amount"] = price
    return event


def iter_events(
    archive: Path,
    member: str,
    *,
    run_id: str,
    secret: str,
    start: datetime | None = None,
    end: datetime | None = None,
    start_row: int = 0,
    stats: ReadStats | None = None,
) -> Iterator[ReplayRow]:
    """Mapped events of `member` with `start <= event_time < end`, after `start_row`, in file order."""
    import pyarrow as pa  # data group; imported here so the rest of the CLI works without it
    import pyarrow.compute as pc

    if not secret:
        raise rees46.Rees46Error(
            "EVENT_HASH_SECRET is empty: the sessions cannot be hashed (`uv run shop env`)"
        )
    stats = ReadStats() if stats is None else stats
    types = {name: pa.string() for name in READ_COLUMNS}
    types["price"] = pa.float64()
    row = 0  # data rows before the current block
    previous: str | None = None
    # Naive timestamps, all UTC: pyarrow needs a time-zone database for zone-aware ones (absent on Windows).
    utc = pa.timestamp("s")
    with rees46.open_csv_stream(archive, member) as stream:
        rees46.check_header(stream)
    with rees46.open_csv_stream(archive, member) as stream:
        for batch in rees46._batches(stream, READ_COLUMNS, types):
            table = pa.Table.from_batches([batch])
            times = table["event_time"].combine_chunks()
            _check_order(times, previous, row, member)
            size = len(times)
            if size == 0:
                continue
            previous = times[-1].as_py()
            # The file is sorted (checked above): the block's rows in range are one slice [low, high).
            moments = pc.strptime(times, format=rees46.TIME_FORMAT, unit="s")
            low = max(0, min(size, start_row - row))
            if start is not None:
                low = max(low, pc.sum(pc.less(moments, pa.scalar(_naive(start), type=utc))).as_py() or 0)
            high = size
            if end is not None:
                high = pc.sum(pc.less(moments, pa.scalar(_naive(end), type=utc))).as_py() or 0
            low = min(low, high)
            stats.rows_read += high
            stats.skipped_before += low
            if high > low:
                yield from _map_slice(
                    table.slice(low, high - low),
                    moments.slice(low, high - low),
                    member,
                    row + low,
                    run_id,
                    secret,
                    stats,
                )
            row += size
            if high < size:
                stats.reached_end = True
                return


def _map_slice(
    table, moments, member: str, first_row_before: int, run_id: str, secret: str, stats: ReadStats
):
    """The rows of one block inside the range, mapped (one HMAC per distinct session of the block)."""
    import pyarrow as pa

    # "2019-10-01 00:00:00 UTC" -> "2019-10-01T00:00:00.000Z" by slicing: the format was checked by strptime
    # (pc.strftime takes about 14 s per 64 MB block on Windows).
    stamps = [f"{text[:10]}T{text[11:19]}.000Z" for text in table["event_time"].to_pylist()]
    columns = [table[name].to_pylist() for name in READ_COLUMNS[1:]]
    sessions: dict[str, str] = {}
    row = first_row_before
    seconds = moments.cast(pa.int64()).to_pylist()
    for epoch, stamp, kind, product_id, category_id, category_code, brand, price, user_session in zip(
        seconds, stamps, *columns, strict=True
    ):
        row += 1
        mapped = TYPE_MAP.get(kind or "")
        if mapped is None:
            stats.unknown_types[kind or ""] += 1
            continue
        session = sessions.get(user_session)
        if session is None:
            session = sessions[user_session] = session_hash(user_session or "", secret)
        event = map_row(
            member, row, stamp, mapped, product_id, category_id, category_code, brand, price, session, run_id
        )
        stats.events += 1
        yield ReplayRow(row, datetime.fromtimestamp(epoch, UTC), event)


def _naive(moment: datetime) -> datetime:
    """The same instant as a naive UTC datetime (a naive argument is taken as UTC)."""
    return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment


def _check_order(times, previous: str | None, rows_before: int, member: str) -> None:
    """Raise when a row is earlier than the row before (the early stop at `end` relies on file order)."""
    import pyarrow as pa
    import pyarrow.compute as pc

    if len(times) == 0:
        return
    earlier = times if previous is None else pa.concat_arrays([pa.array([previous]), times])
    back = pc.less(earlier[1:], earlier[:-1])
    if pc.any(back).as_py():
        index = pc.index(back, True).as_py()
        offset = 1 if previous is None else 0
        raise rees46.Rees46Error(
            f"{member} is not sorted by event_time: row {rows_before + index + offset + 1} is earlier than the "
            "row before; the reader stops at `end` only on a sorted file"
        )


# --- `shop data preview rees46` ----------------------------------------------------------------------------

PREVIEW_MAX = 20  # CLAUDE.md: data previews show 20 rows at most
PREVIEW_RUN_ID = "preview"


def parse_bound(text: str | None, *, is_end: bool) -> datetime | None:
    """`2019-10-07` or `2019-10-07T12:00[:00]` (UTC). A bare date as the end means the end of that day."""
    if not text:
        return None
    try:
        if len(text) == 10:
            day = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)
            return day + timedelta(days=1) if is_end else day
        return datetime.fromisoformat(text).replace(tzinfo=UTC)
    except ValueError as error:
        raise rees46.Rees46Error(
            f"not a date or time: {text!r} (use 2019-10-07 or 2019-10-07T12:00)"
        ) from error


def run_preview(
    repo_root: Path,
    months: list[str] | None = None,
    start_text: str | None = None,
    end_text: str | None = None,
    limit: int = 3,
    count: bool = False,
    write: Callable[[str], None] = sys.stdout.write,
) -> int:
    """Print the first `limit` mapped events of the range (JSON lines), or with `count` read the whole range
    and print how many events it holds and how fast they were read and mapped. Nothing is sent anywhere."""
    started = time.monotonic()
    stats = ReadStats()
    try:
        if not 1 <= limit <= PREVIEW_MAX:
            raise rees46.Rees46Error(f"--limit must be between 1 and {PREVIEW_MAX}")
        start = parse_bound(start_text, is_end=False)
        end = parse_bound(end_text, is_end=True)
        if start and end and end <= start:
            raise rees46.Rees46Error("--to is before --from")
        pin = rees46.load_pin(repo_root)
        entries = {entry.path: entry for entry in read_manifest(repo_root)}
        files = pin.select(months)
        missing = [file.name for file in files if not rees46.recorded_and_present(repo_root, file, entries)]
        if missing:
            raise rees46.Rees46Error(
                f"not fetched and recorded yet: {missing}; run `uv run shop data fetch rees46`"
            )
        secret = events.password_of(repo_root, SECRET_KEY)
        shown = 0
        for file in files:
            rows = iter_events(
                repo_root / file.relative_path,
                file.name,
                run_id=PREVIEW_RUN_ID,
                secret=secret,
                start=start,
                end=end,
                stats=stats,
            )
            for item in rows:
                if count:
                    continue
                write(json.dumps({"row": item.row, "file": file.name, "event": item.event}) + "\n")
                shown += 1
                if shown >= limit:
                    rows.close()
                    break
            if shown >= limit and not count:
                break
    except (rees46.Rees46Error, events.EventsError, ManifestError, OSError) as error:
        print(f"shop data preview rees46: {error}", file=sys.stderr)
        return 1
    seconds = time.monotonic() - started
    unknown = (
        ", ".join(f"{name or '(empty)'} {n:,}" for name, n in stats.unknown_types.most_common()) or "none"
    )
    rate = stats.rows_read / seconds if seconds else 0.0
    write(
        f"{'Counted' if count else 'Shown'}: {stats.events if count else shown:,} events; rows read "
        f"{stats.rows_read:,} (skipped before the range {stats.skipped_before:,}; unknown types: {unknown}); "
        f"{seconds:.1f} s, {rate:,.0f} rows/s read and mapped.\n"
    )
    return 0
