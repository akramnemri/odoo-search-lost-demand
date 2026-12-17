"""`uv run shop replay`: REES46 events into the event stream, as if live (Task 7.3, FR12, 04 §7, §11.5).

    uv run shop replay --from 2019-10-01 --to 2019-10-07 --speed 60 [--max-rate N] [--batch N]
    uv run shop replay --resume [RUN_ID]

Rows come from `rees46_reader.iter_events` (Task 7.2) in file order. This module only paces, sends and
remembers where it is:

- **Time shift and pacing.** An event is due at `anchor + (event_time - origin) / speed` (wall clock) and
  its `@timestamp` is that due time (04 §7: "now + (event_time - replay_start) / speed"). The anchor is the
  moment the first event arrives from the reader, so skipping rows at the start of the zip does not make the
  replay late. `origin` is `--from` for a new run; on a resume it is the event time of the checkpoint's row,
  and the anchor is again "now": the replay goes on from now, and the dashboards show the pause as a gap
  (supervisor, 2026-12-17, decision A1).
- **Bulk requests.** Due events are sent together when `--batch` events are waiting or the oldest waiting
  one has waited `FLUSH_SECONDS` since it joined the request (not since it was due: behind schedule every
  event is overdue, and requests of one event would follow; found in the Task 7.4 run). `--max-rate` caps
  the average events/s (each request waits until the previous ones fit under the cap). No refresh is asked
  for (`events.bulk_create(refresh=None)`).
- **Per-event outcome.** 201 stored; 409 already stored (`event.id` is the same for the same row of the
  same file, so a resume cannot store a row twice); 400 refused by the strict mapping or the ingest rules,
  counted and written to `refused.jsonl` (row, `event.id`, status, error type and reason: the pipeline's
  messages never repeat a value); 429 or 5xx: those events are sent again. A request that gets no answer
  (or not HTTP 200) is sent again; after `RETRIES` retries the replay stops at its last checkpoint and says
  how to resume.
- **Checkpoint.** `results/<run id>/checkpoint.json` (git-ignored) is written after every answered
  request: the file and row of the last event of that request, its event time and the counts. Rows are sent
  in order, so every row up to the checkpoint has an answer. `--resume` re-reads the zip up to that row (a
  zip cannot seek; about 300,000 rows/s were skipped in Task 7.2) and goes on after it.
- **Stop.** The first Ctrl+C lets the request in flight finish, sends the events already due, writes the
  checkpoint and the run record, and exits 130. A second Ctrl+C stops at once; the checkpoint written after
  the last answered request is still valid.
- **Live metrics.** Every `METRICS_SECONDS` one line: events answered, events/s over the interval, lag (how
  late the last request left after its last event was due), the replay time reached and the row.

Outputs (git-ignored): `results/replay-<UTC time>/run.json`, `checkpoint.json` and, when events were
refused, `refused.jsonl`. `labels.run_id` is the run ID, kept on a resume. Events are `source: rees46`,
`traffic: replay`: the lost-demand job and the shop dashboards count `source: shop` only.
"""

from __future__ import annotations

import json
import platform
import shutil
import signal
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import events, snapshot
from shoptools.data import rees46, rees46_reader
from shoptools.data.manifest import ManifestError, read_manifest
from shoptools.doctor.expected import VERSIONS_FILE, load_expected

RESULTS_DIR = Path("results")
RUN_PREFIX = "replay-"
CHECKPOINT_FILE = "checkpoint.json"
RUN_FILE = "run.json"
REFUSED_FILE = "refused.jsonl"
DEFAULT_BATCH = 2000
MAX_BATCH = 10_000
FLUSH_SECONDS = 0.5  # the oldest due event waits at most this long before its request leaves
METRICS_SECONDS = 5.0
WAIT_SLICE_SECONDS = 0.2  # a wait is cut in slices this long, so a Ctrl+C is seen quickly
RETRIES = 3  # attempts after the first, for a request without answer and for events answered 429 or 5xx
RETRY_BASE_SECONDS = 1.0  # 1 s, 2 s, 4 s
REQUEST_TIMEOUT_SECONDS = 60.0  # one bulk request of up to MAX_BATCH events
INTERRUPTED = 130  # exit code after Ctrl+C, as a shell reports it
RESOURCES_FILE = "resources.jsonl"
WATCH_SECONDS = 30.0  # one resource sample (heap, store, free disk) this often (Task 7.4)
SUMMARY_FILE = Path("results") / "summary" / "rees46-volume.md"
NODE_STATS = (
    "/_nodes/stats/jvm,indices?filter_path=nodes.*.jvm.mem.heap_used_percent,"
    "nodes.*.jvm.mem.heap_used_in_bytes,nodes.*.indices.docs.count,nodes.*.indices.store.size_in_bytes"
)

Clock = Callable[[], float]
Sleep = Callable[[float], None]
Send = Callable[[Sequence[events.Event]], list[dict[str, Any]]]
Watch = Callable[[float, int], str | None]  # (now, events answered) -> a reason to stop, or None


class ReplayError(Exception):
    """A clear message for the user; the command prints it and exits 1."""


# --- pacing ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Schedule:
    """When an event is due on the wall clock (seconds since the epoch, as `time.time()`)."""

    origin: datetime  # event time that is due at `anchor`
    anchor: float
    speed: float

    def due(self, event_time: datetime) -> float:
        return self.anchor + (event_time - self.origin).total_seconds() / self.speed


def stamp(moment: float) -> str:
    """Wall-clock seconds as the `@timestamp` the stream wants: ISO 8601, milliseconds, UTC, `Z`."""
    return datetime.fromtimestamp(moment, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class RateLimit:
    """At most `rate` events/s on average: a request of n events leaves no earlier than `free_at`, which then
    moves n / rate seconds later. `rate` None means no cap."""

    rate: float | None
    free_at: float = 0.0

    def wait_before(self, now: float) -> float:
        return 0.0 if self.rate is None else max(0.0, self.free_at - now)

    def sent(self, count: int, now: float) -> None:
        if self.rate is not None:
            self.free_at = max(self.free_at, now) + count / self.rate


# --- state -----------------------------------------------------------------------------------------------


@dataclass
class Counts:
    sent: int = 0  # events with a final answer (stored + duplicates + refused)
    stored: int = 0
    duplicates: int = 0
    refused: int = 0
    retried: int = 0  # events sent again after a 429 or 5xx, or with a request that got no answer
    requests: int = 0


@dataclass
class Checkpoint:
    """Where a run is: every row up to (`file`, `row`) has had its final answer."""

    run_id: str
    start: str  # --from, ISO 8601 UTC
    end: str  # --to (excluded), ISO 8601 UTC
    speed: float
    max_rate: float | None
    batch: int
    file: str | None = None  # None: nothing answered yet
    row: int = 0
    event_time: str | None = None  # of that row, ISO 8601 UTC
    finished: bool = False
    stopped: str | None = None  # why the last session ended early: "ctrl-c" or an error
    counts: Counts = field(default_factory=Counts)
    updated_at: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Checkpoint:
        data = dict(data)
        data["counts"] = Counts(**data.get("counts", {}))
        return cls(**data)


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Written whole or not at all: a stop during the write leaves the previous file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".partial")
    partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    partial.replace(path)


def save_checkpoint(folder: Path, checkpoint: Checkpoint, now: float) -> None:
    checkpoint.updated_at = stamp(now)
    write_json(folder / CHECKPOINT_FILE, asdict(checkpoint))


def load_checkpoint(folder: Path) -> Checkpoint:
    path = folder / CHECKPOINT_FILE
    try:
        return Checkpoint.from_json(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as error:
        raise ReplayError(f"cannot read {path.as_posix()} ({error})") from error


def find_run(repo_root: Path, run_id: str | None) -> Path:
    """The run folder to resume: `run_id`, or the latest replay run that is not finished."""
    results = repo_root / RESULTS_DIR
    if run_id:
        folder = results / run_id
        if not (folder / CHECKPOINT_FILE).is_file():
            raise ReplayError(f"no checkpoint for run {run_id!r} in {RESULTS_DIR.as_posix()}/")
        return folder
    folders = sorted(results.glob(f"{RUN_PREFIX}*/{CHECKPOINT_FILE}"), reverse=True)  # names sort by time
    for path in folders:
        if not load_checkpoint(path.parent).finished:
            return path.parent
    raise ReplayError("no unfinished replay run to resume; start one with --from and --to")


# --- stop on Ctrl+C --------------------------------------------------------------------------------------


class StopFlag:
    """The first Ctrl+C asks for a clean stop; a second one stops at once (KeyboardInterrupt)."""

    def __init__(self) -> None:
        self.requested = False
        self._previous: Any = None

    def request(self, *_: object) -> None:
        if self.requested:
            raise KeyboardInterrupt
        self.requested = True

    def __enter__(self) -> StopFlag:
        self._previous = signal.signal(signal.SIGINT, self.request)
        return self

    def __exit__(self, *_: object) -> None:
        signal.signal(signal.SIGINT, self._previous)


# --- the engine ------------------------------------------------------------------------------------------


@dataclass
class Engine:
    """Paces rows, sends them in bulk, records each answer and the checkpoint. Clock, sleep, sender and
    output are injected, so the tests run it without waiting and without Elasticsearch."""

    send: Send
    checkpoint: Checkpoint
    save: Callable[[Checkpoint, float], None]
    refused: Callable[[dict[str, Any]], None]
    write: Callable[[str], object]
    stop: StopFlag
    clock: Clock = time.time
    sleep: Sleep = time.sleep
    origin: datetime | None = None  # None: the run's --from (a resume passes the checkpoint's event time)
    schedule: Schedule | None = None
    limit: RateLimit = field(default_factory=lambda: RateLimit(None))
    # (file, row, due time, time it joined the batch): a request leaves FLUSH_SECONDS after its oldest
    # event joined, so a replay behind schedule (every event already overdue) still sends full requests.
    _batch: list[tuple[str, rees46_reader.ReplayRow, float, float]] = field(default_factory=list)
    _metrics_at: float = 0.0
    _metrics_sent: int = 0
    lag: float = 0.0
    watch: Watch | None = None  # resource sample and disk guard, every WATCH_SECONDS (Task 7.4)
    _watched_at: float | None = None
    stop_reason: str | None = None  # set when the watch stopped the replay

    def __post_init__(self) -> None:
        self.limit = RateLimit(self.checkpoint.max_rate)

    def run(self, rows: Iterable[tuple[str, rees46_reader.ReplayRow]]) -> bool:
        """Send every row; False when a stop was asked for before the end (the due events are still sent)."""
        self._watch(force=True)
        for file_name, item in rows:
            if self.schedule is None:
                origin = self.origin or datetime.fromisoformat(self.checkpoint.start)
                self.schedule = Schedule(origin, self.clock(), self.checkpoint.speed)
                self._metrics_at = self.clock()
            due = self.schedule.due(item.event_time)
            if not self._wait_until(due):
                break
            item.event["@timestamp"] = stamp(due)
            self._batch.append((file_name, item, due, self.clock()))
            if len(self._batch) >= self.checkpoint.batch:
                self.flush()
            self._metrics()
        self.flush()
        self._metrics(force=True)
        self._watch(force=True, final=True)
        return not self.stop.requested

    def _watch(self, force: bool = False, final: bool = False) -> None:
        if self.watch is None:
            return
        now = self.clock()
        if not force and self._watched_at is not None and now - self._watched_at < WATCH_SECONDS:
            return
        self._watched_at = now
        reason = self.watch(now, self.checkpoint.counts.sent)
        if reason and not final and not self.stop.requested:
            self.stop_reason = reason
            self.stop.requested = True
            self.write(f"  stopping: {reason}\n")

    def _wait_until(self, due: float) -> bool:
        """Sleep until `due`, sending the waiting events when their time is up; False on a stop request."""
        while True:
            if self.stop.requested:
                return False
            now = self.clock()
            if self._batch and now >= self._batch[0][3] + FLUSH_SECONDS:
                self.flush()
                continue
            if now >= due:
                return True
            until = min(due, self._batch[0][3] + FLUSH_SECONDS) if self._batch else due
            self.sleep(min(until - now, WAIT_SLICE_SECONDS))
            self._metrics()

    def flush(self) -> None:
        if not self._batch:
            return
        batch, self._batch = self._batch, []
        wait = self.limit.wait_before(self.clock())
        while wait > 0:  # not cut short by a stop request: these events are due and are sent
            self.sleep(min(wait, WAIT_SLICE_SECONDS))
            wait = self.limit.wait_before(self.clock())
        self.lag = max(0.0, self.clock() - batch[-1][2])
        self._send_with_retries([item for _, item, _, _ in batch])
        self.limit.sent(len(batch), self.clock())
        file_name, last, _, _ = batch[-1]
        self.checkpoint.file = file_name
        self.checkpoint.row = last.row
        self.checkpoint.event_time = last.event_time.isoformat()
        self.save(self.checkpoint, self.clock())

    def _send_with_retries(self, items: list[rees46_reader.ReplayRow]) -> None:
        counts = self.checkpoint.counts
        pending = items
        last_error = ""
        for attempt in range(RETRIES + 1):
            if attempt:
                self.sleep(RETRY_BASE_SECONDS * 2 ** (attempt - 1))
                counts.retried += len(pending)
            try:
                answers = self.send([item.event for item in pending])
            except events.EventsError as error:
                last_error = str(error)
                continue
            counts.requests += 1
            again = []
            for item, answer in zip(pending, answers, strict=True):
                status = answer.get("status", 0)
                if status == 201:
                    counts.stored += 1
                elif status == 409:
                    counts.duplicates += 1
                elif status == 429 or status >= 500:
                    again.append(item)
                    last_error = f"HTTP {status} for some events"
                    continue
                else:
                    counts.refused += 1
                    self.refused(_refusal(item, answer))
                counts.sent += 1
            pending = again
            if not pending:
                return
        raise ReplayError(
            f"{len(pending)} events still without a final answer after {RETRIES} retries ({last_error})"
        )

    def _metrics(self, force: bool = False) -> None:
        self._watch()
        now = self.clock()
        seconds = now - self._metrics_at
        if not force and seconds < METRICS_SECONDS:
            return
        sent = self.checkpoint.counts.sent
        rate = (sent - self._metrics_sent) / seconds if seconds > 0 else 0.0
        self._metrics_at, self._metrics_sent = now, sent
        reached = (self.checkpoint.event_time or "-")[:19].replace("T", " ")
        self.write(
            f"  sent {sent:,} ({rate:,.0f} events/s)  lag {self.lag:.1f} s  replay time {reached}  "
            f"row {self.checkpoint.row:,}\n"
        )


def _refusal(item: rees46_reader.ReplayRow, answer: dict[str, Any]) -> dict[str, Any]:
    error = answer.get("error", {})
    while "caused_by" in error and error.get("type") != "illegal_argument_exception":
        error = error["caused_by"]
    return {
        "row": item.row,
        "event_id": item.event["event"]["id"],
        "status": answer.get("status"),
        "type": error.get("type", ""),
        "reason": error.get("reason", ""),
    }


# --- resources (Task 7.4) -------------------------------------------------------------------------------


def node_figures(call: events.EsCall) -> dict[str, int]:
    """Heap, documents and store size of the Elasticsearch node(s), as `shop_tools` may read them (cluster
    `monitor`; the data stream's own stats need an index privilege it does not have). Node level: every
    index of the node is counted, not only the event stream."""
    response = call("GET", NODE_STATS)
    if response.status != 200:
        raise events.EventsError(f"node stats answered HTTP {response.status}")
    nodes = list(response.body.get("nodes", {}).values())
    return {
        "heap_percent": max(node["jvm"]["mem"]["heap_used_percent"] for node in nodes),
        "heap_used_bytes": sum(node["jvm"]["mem"]["heap_used_in_bytes"] for node in nodes),
        "node_docs": sum(node["indices"]["docs"]["count"] for node in nodes),
        "store_bytes": sum(node["indices"]["store"]["size_in_bytes"] for node in nodes),
    }


@dataclass
class ResourceWatch:
    """One sample per call, appended to `resources.jsonl`; a reason to stop when free disk is below the
    doctor's minimum (Docker's disk file lives on the same drive as the repository on this machine)."""

    figures: Callable[[], dict[str, int]]
    disk_free: Callable[[], int]
    minimum_free_bytes: float
    record: Callable[[dict[str, Any]], None]

    def __call__(self, now: float, answered: int) -> str | None:
        sample: dict[str, Any] = {"at": stamp(now), "answered": answered}
        try:
            sample.update(self.figures())
        except (events.EventsError, KeyError, ValueError) as error:
            sample["error"] = str(error)
        free = self.disk_free()
        sample["disk_free_bytes"] = free
        self.record(sample)
        if free < self.minimum_free_bytes:
            return (
                f"free disk {free / 1e9:.1f} GB is below the doctor's minimum "
                f"{self.minimum_free_bytes / 1e9:g} GB"
            )
        return None


def _append_line(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\n")


# --- the command -----------------------------------------------------------------------------------------


def file_month(file: rees46.PinnedFile) -> tuple[datetime, datetime]:
    """The month a REES46 file covers, from its name (`2019-Oct.csv`)."""
    first = datetime.strptime(file.name[:8], "%Y-%b").replace(tzinfo=UTC)
    after = (
        first.replace(year=first.year + 1, month=1)
        if first.month == 12
        else first.replace(month=first.month + 1)
    )
    return first, after


def files_for(repo_root: Path, start: datetime, end: datetime) -> list[rees46.PinnedFile]:
    """The pinned files the range touches, in time order; each must be fetched and recorded."""
    pin = rees46.load_pin(repo_root)
    files = sorted(
        (file for file in pin.files if file_month(file)[0] < end and start < file_month(file)[1]),
        key=lambda file: file_month(file)[0],
    )
    if not files:
        raise ReplayError("no REES46 file covers this range (docs/setup/versions.toml, [datasets.rees46])")
    entries = {entry.path: entry for entry in read_manifest(repo_root)}
    missing = [file.name for file in files if not rees46.recorded_and_present(repo_root, file, entries)]
    if missing:
        raise ReplayError(f"not fetched and recorded yet: {missing}; run `uv run shop data fetch rees46`")
    return files


def rows_of(
    repo_root: Path,
    files: list[rees46.PinnedFile],
    checkpoint: Checkpoint,
    secret: str,
    stats: rees46_reader.ReadStats,
) -> Iterator[tuple[str, rees46_reader.ReplayRow]]:
    """The rows still to send: after the checkpoint's row, inside the run's range."""
    names = [file.name for file in files]
    first = names.index(checkpoint.file) if checkpoint.file in names else 0
    for file in files[first:]:
        start_row = checkpoint.row if file.name == checkpoint.file else 0
        for item in rees46_reader.iter_events(
            repo_root / file.relative_path,
            file.name,
            run_id=checkpoint.run_id,
            secret=secret,
            start=datetime.fromisoformat(checkpoint.start),
            end=datetime.fromisoformat(checkpoint.end),
            start_row=start_row,
            stats=stats,
        ):
            yield file.name, item


@dataclass(frozen=True)
class Request:
    start: str | None
    end: str | None
    speed: float | None
    max_rate: float | None
    batch: int | None
    resume: str | None  # "" = the latest unfinished run; None = a new run


def prepare(repo_root: Path, request: Request, now: datetime) -> tuple[Path, Checkpoint]:
    """The run folder and its checkpoint: a new run, or the one to resume (parameters checked)."""
    if request.speed is not None and request.speed <= 0:
        raise ReplayError("--speed must be greater than 0 (60 = one hour of 2019 in one minute)")
    if request.max_rate is not None and request.max_rate <= 0:
        raise ReplayError("--max-rate must be greater than 0 events/s")
    if request.batch is not None and not 1 <= request.batch <= MAX_BATCH:
        raise ReplayError(f"--batch must be between 1 and {MAX_BATCH:,}")
    start = _bound(request.start, is_end=False)
    end = _bound(request.end, is_end=True)
    if request.resume is not None:
        folder = find_run(repo_root, request.resume or None)
        checkpoint = load_checkpoint(folder)
        if checkpoint.finished:
            raise ReplayError(f"run {checkpoint.run_id} is finished: nothing to resume")
        given = {"--from": (start, checkpoint.start), "--to": (end, checkpoint.end)}
        changed = [name for name, (value, saved) in given.items() if value and value.isoformat() != saved]
        if request.speed is not None and request.speed != checkpoint.speed:
            changed.append("--speed")
        if changed:
            raise ReplayError(
                f"{', '.join(changed)} differ from run {checkpoint.run_id}'s; resume without them, "
                "or start a new run"
            )
        if request.max_rate is not None:
            checkpoint.max_rate = request.max_rate
        if request.batch is not None:
            checkpoint.batch = request.batch
        checkpoint.stopped = None
        return folder, checkpoint
    if start is None or end is None or request.speed is None:
        raise ReplayError("a new run needs --from, --to and --speed (or --resume to go on with one)")
    if end <= start:
        raise ReplayError("--to is not after --from")
    run_id = f"{RUN_PREFIX}{now.strftime('%Y%m%dT%H%M%SZ')}"
    folder = repo_root / RESULTS_DIR / run_id
    if folder.exists():
        raise ReplayError(f"{folder.as_posix()} exists already; start again in a second")
    checkpoint = Checkpoint(
        run_id=run_id,
        start=start.isoformat(),
        end=end.isoformat(),
        speed=request.speed,
        max_rate=request.max_rate,
        batch=request.batch or DEFAULT_BATCH,
    )
    return folder, checkpoint


def _bound(text: str | None, *, is_end: bool) -> datetime | None:
    try:
        return rees46_reader.parse_bound(text, is_end=is_end)
    except rees46.Rees46Error as error:
        raise ReplayError(str(error)) from error


def command_line(checkpoint: Checkpoint, resumed: bool) -> str:
    if resumed:
        return f"uv run shop replay --resume {checkpoint.run_id}"
    rate = f" --max-rate {checkpoint.max_rate:g}" if checkpoint.max_rate else ""
    return (
        f"uv run shop replay --from {checkpoint.start} --to {checkpoint.end} --speed {checkpoint.speed:g}"
        f"{rate} --batch {checkpoint.batch}"
    )


def run_replay(
    repo_root: Path,
    request: Request,
    write: Callable[[str], object] = sys.stdout.write,
    send: Send | None = None,
    clock: Clock = time.time,
    sleep: Sleep = time.sleep,
    stop: StopFlag | None = None,
    watch: Watch | None = None,
) -> int:
    started = clock()
    stats = rees46_reader.ReadStats()
    try:
        folder, checkpoint = prepare(repo_root, request, datetime.fromtimestamp(started, UTC))
        resumed = request.resume is not None
        files = files_for(
            repo_root, datetime.fromisoformat(checkpoint.start), datetime.fromisoformat(checkpoint.end)
        )
        secret = events.password_of(repo_root, rees46_reader.SECRET_KEY)
        if send is None:
            call = events.es_caller(
                "shop_tools",
                events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"),
                timeout=REQUEST_TIMEOUT_SECONDS,
            )

            def send(batch: Sequence[events.Event]) -> list[dict[str, Any]]:
                return events.bulk_create(call, events.STREAM, batch, refresh=None)

            if watch is None:
                minimum = load_expected(repo_root / VERSIONS_FILE).disk_free_gb_fail * 1e9
                watch = ResourceWatch(
                    figures=lambda: node_figures(call),
                    disk_free=lambda: shutil.disk_usage(repo_root).free,
                    minimum_free_bytes=minimum,
                    record=lambda sample: _append_line(folder / RESOURCES_FILE, sample),
                )

    except (ReplayError, rees46.Rees46Error, events.EventsError, ManifestError, OSError) as error:
        write(f"shop replay: {error}\n")
        return 1
    span = datetime.fromisoformat(checkpoint.end) - datetime.fromisoformat(checkpoint.start)
    write(
        f"{'Resuming' if resumed else 'Replay'} {checkpoint.run_id}: {checkpoint.start} to {checkpoint.end} "
        f"(excluded) at speed {checkpoint.speed:g} "
        f"(about {span.total_seconds() / checkpoint.speed / 60:,.1f} min for the whole range), "
        f"max rate {checkpoint.max_rate or 'none'}, batch {checkpoint.batch:,}; "
        f"into {events.STREAM} as source rees46, traffic replay.\n"
    )
    if resumed and checkpoint.row:
        write(f"Reading {checkpoint.file} up to row {checkpoint.row:,} again (a zip cannot seek)...\n")
    write("Ctrl+C stops cleanly (the events due are sent and the checkpoint written); twice stops at once.\n")
    meta = _run_meta(repo_root, folder, checkpoint, resumed, started)
    write_json(folder / RUN_FILE, meta)
    refused_path = folder / REFUSED_FILE

    def refused(record: dict[str, Any]) -> None:
        _append_line(refused_path, record)

    origin = datetime.fromisoformat(checkpoint.event_time) if resumed and checkpoint.event_time else None
    counts_before = asdict(checkpoint.counts)
    outcome = 0
    with stop or StopFlag() as flag:
        engine = Engine(
            send=send,
            checkpoint=checkpoint,
            save=lambda point, now: save_checkpoint(folder, point, now),
            refused=refused,
            write=write,
            stop=flag,
            clock=clock,
            sleep=sleep,
            origin=origin,
            watch=watch,
        )
        try:
            finished = engine.run(rows_of(repo_root, files, checkpoint, secret, stats))
            checkpoint.finished = finished
            if not finished and engine.stop_reason:
                checkpoint.stopped = engine.stop_reason
                write(f"shop replay: stopped: {engine.stop_reason}; free some space, then resume\n")
                outcome = 1
            elif not finished:
                checkpoint.stopped = "ctrl-c"
                outcome = INTERRUPTED
        except (ReplayError, rees46.Rees46Error) as error:
            checkpoint.stopped = str(error)
            write(f"shop replay: {error}\n")
            outcome = 1
        save_checkpoint(folder, checkpoint, clock())
    _finish_meta(folder, meta, checkpoint, counts_before, stats, started, clock())
    counts = checkpoint.counts
    write(
        f"{'Finished' if checkpoint.finished else 'Stopped'}: {counts.stored:,} stored, "
        f"{counts.duplicates:,} already stored, {counts.refused:,} refused, {counts.retried:,} sent again "
        f"(whole run); rows read this session {stats.rows_read:,} (skipped {stats.skipped_before:,}); "
        f"{clock() - started:,.1f} s. Run folder: {RESULTS_DIR.as_posix()}/{checkpoint.run_id}/\n"
    )
    if not checkpoint.finished:
        write(f"Resume with: uv run shop replay --resume {checkpoint.run_id}\n")
    return outcome


def _run_meta(
    repo_root: Path, folder: Path, checkpoint: Checkpoint, resumed: bool, started: float
) -> dict[str, Any]:
    """run.json (04 §12): the first session's record, plus one entry per resume."""
    session = {
        "command": command_line(checkpoint, resumed),
        "started_at": stamp(started),
        "git": snapshot.git_sha(repo_root),
    }
    path = folder / RUN_FILE
    if resumed and path.is_file():
        meta = json.loads(path.read_text(encoding="utf-8"))
        meta.setdefault("sessions", []).append(session)
        return meta
    return {
        "kind": "replay",
        "run_id": checkpoint.run_id,
        "command": session["command"],
        "git": session["git"],
        "stream": events.STREAM,
        "source": rees46_reader.SOURCE,
        "traffic": rees46_reader.TRAFFIC,
        "range": {"from": checkpoint.start, "to": checkpoint.end},
        "speed": checkpoint.speed,
        "max_rate": checkpoint.max_rate,
        "batch": checkpoint.batch,
        "data": [
            {"path": entry.path, "sha256": entry.sha256}
            for entry in read_manifest(repo_root)
            if entry.path.startswith(rees46.RAW_DIR.as_posix())
        ],
        "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "started_at": session["started_at"],
        "sessions": [session],
    }


def _finish_meta(
    folder: Path,
    meta: dict[str, Any],
    checkpoint: Checkpoint,
    counts_before: dict[str, int],
    stats: rees46_reader.ReadStats,
    started: float,
    ended: float,
) -> None:
    counts = asdict(checkpoint.counts)
    session = meta["sessions"][-1]
    session.update(
        ended_at=stamp(ended),
        seconds=round(ended - started, 1),
        stopped=checkpoint.stopped,
        counts={key: counts[key] - counts_before.get(key, 0) for key in counts},
        rows_read=stats.rows_read,
        rows_skipped=stats.skipped_before,
        unknown_types=dict(stats.unknown_types),
    )
    meta.update(ended_at=stamp(ended), finished=checkpoint.finished, counts=counts)
    write_json(folder / RUN_FILE, meta)


# --- `shop replay summary` (Task 7.4) ---------------------------------------------------------------------


def latest_run(repo_root: Path, run_id: str | None) -> Path:
    """The run folder to summarize: `run_id`, or the latest replay run with a run record."""
    results = repo_root / RESULTS_DIR
    if run_id:
        folder = results / run_id
        if not (folder / RUN_FILE).is_file():
            raise ReplayError(f"no run record for {run_id!r} in {RESULTS_DIR.as_posix()}/")
        return folder
    found = sorted(results.glob(f"{RUN_PREFIX}*/{RUN_FILE}"))
    if not found:
        raise ReplayError("no replay run yet: nothing to summarize")
    return found[-1].parent


def read_samples(folder: Path) -> list[dict[str, Any]]:
    path = folder / RESOURCES_FILE
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def volume_figures(meta: dict[str, Any], samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Rates, store growth, heap and disk from the run record and its resource samples.

    Rates come from the samples, not from the sessions' durations: a session ended without its record (the
    process stopped from outside) has no duration. Pairs of samples more than two intervals apart span a
    pause between sessions and are left out."""
    figures: dict[str, Any] = {
        "seconds": None,
        "mean_rate": None,
        "peak_rate": None,
        "bytes_per_event": None,
        "store_growth_bytes": None,
        "heap_percent_max": None,
        "heap_used_bytes_max": None,
        "disk_free_first": None,
        "disk_free_min": None,
        "disk_free_last": None,
        "samples": len(samples),
    }
    timed = [(datetime.fromisoformat(sample["at"]).timestamp(), sample) for sample in samples]
    pairs = [
        (t2 - t1, later["answered"] - earlier["answered"])
        for (t1, earlier), (t2, later) in zip(timed, timed[1:], strict=False)
        if 0 < t2 - t1 <= 2 * WATCH_SECONDS and later["answered"] >= earlier["answered"]
    ]
    if pairs:
        seconds = sum(dt for dt, _ in pairs)
        figures["seconds"] = round(seconds, 1)
        figures["mean_rate"] = sum(done for _, done in pairs) / seconds
        figures["peak_rate"] = max(done / dt for dt, done in pairs)
    with_store = [sample for sample in samples if "store_bytes" in sample]
    if len(with_store) >= 2:
        first, last = with_store[0], with_store[-1]
        growth = last["store_bytes"] - first["store_bytes"]
        docs = last["node_docs"] - first["node_docs"]
        figures["store_growth_bytes"] = growth
        figures["bytes_per_event"] = growth / docs if docs > 0 else None
    if with_store:
        figures["heap_percent_max"] = max(sample["heap_percent"] for sample in with_store)
        figures["heap_used_bytes_max"] = max(sample["heap_used_bytes"] for sample in with_store)
    disks = [sample["disk_free_bytes"] for sample in samples if "disk_free_bytes" in sample]
    if disks:
        figures["disk_free_first"], figures["disk_free_min"], figures["disk_free_last"] = (
            disks[0],
            min(disks),
            disks[-1],
        )
    return figures


def _number(value: float | None, unit: str = "", digits: int = 0) -> str:
    return "—" if value is None else f"{value:,.{digits}f}{unit}"


def _gb(value: float | None) -> str:
    return "—" if value is None else f"{value / 1e9:,.2f} GB"


def _session_text(session: dict[str, Any]) -> str:
    """One session: start, git, duration (or why there is none), how it ended."""
    git = str(session.get("git", "?"))[:7]
    start = str(session.get("started_at", "?"))[:16].replace("T", " ")
    if "seconds" not in session:
        return f"{start} (git {git}), no record (the process was stopped from outside)"
    ended = f", stopped: {session['stopped']}" if session.get("stopped") else ""
    return f"{start} (git {git}), {session['seconds']:,.0f} s{ended}"


def render_summary(
    meta: dict[str, Any], figures: dict[str, Any], run_events: int, all_rees46: int, generated: str
) -> str:
    counts = meta.get("counts", {})
    target = rees46.VOLUME_TARGET
    lines = [
        "# REES46 volume run (Task 7.4, 04 §11.5)",
        "",
        f"Generated by `uv run shop replay summary {meta['run_id']}` on {generated} from "
        f"`results/{meta['run_id']}/` (`run.json`, `resources.jsonl`; not committed) and two counts of the "
        "event stream. Informal: the campaign measure of 04 §11.5 is Task 8.x.",
        "",
        "## Run",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Run | `{meta['run_id']}` |",
        f"| Command | `{meta['command']}` |",
        f"| Git | `{meta['git']}` |",
        f"| Range (event time, 2019, UTC) | {meta['range']['from']} to {meta['range']['to']} (excluded) |",
        f"| Speed / batch | {meta['speed']:g} / {meta['batch']:,} |",
        f"| Max rate (start / last session) | {meta.get('max_rate') or 'none'} / "
        f"{meta.get('max_rate_last') or 'none'} |",
        f"| Sessions (start, resumes) | {len(meta.get('sessions', []))}: "
        + "; ".join(_session_text(session) for session in meta.get("sessions", []))
        + " |",
        f"| Finished | {'yes' if meta.get('finished') else 'no'} |",
        f"| Machine | {meta.get('machine', '?')} |",
        "",
        "## Events",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Stored by this run (201) | {counts.get('stored', 0):,} |",
        f"| Already stored (409) / refused (400) / sent again | {counts.get('duplicates', 0):,} / "
        f"{counts.get('refused', 0):,} / {counts.get('retried', 0):,} |",
        f"| In the stream with this run's `labels.run_id` | {run_events:,} |",
        f"| All `source: rees46` events in the stream | {all_rees46:,} |",
        f"| Target ≥ {target:,} `rees46` events (04 §11.5) | "
        f"{'met' if all_rees46 >= target else 'not met'} |",
        "",
        "## Resources (samples every 30 s; node level: every index of the node)",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Time sending (between samples) | {_number(figures['seconds'], ' s', 1)} |",
        f"| Mean rate (answered events / time sending) | {_number(figures['mean_rate'], ' events/s')} |",
        f"| Peak rate (between two samples) | {_number(figures['peak_rate'], ' events/s')} |",
        f"| Store growth of the node | {_gb(figures['store_growth_bytes'])} |",
        f"| Bytes per event (store growth / document growth) | {_number(figures['bytes_per_event'], ' B')} |",
        f"| Heap used, highest sample | {_number(figures['heap_percent_max'], ' %')} "
        f"({_gb(figures['heap_used_bytes_max'])}) |",
        f"| Free disk (first / lowest / last) | {_gb(figures['disk_free_first'])} / "
        f"{_gb(figures['disk_free_min'])} / {_gb(figures['disk_free_last'])} |",
        f"| Samples | {figures['samples']:,} |",
        "",
        "The rate is what the schedule asked for (speed and `--max-rate`), not the most Elasticsearch can "
        "take. Store size moves with Elasticsearch's segment merges: read bytes per event as an estimate.",
        "",
    ]
    return "\n".join(lines)


def run_summary(
    repo_root: Path,
    run_id: str | None,
    write: Callable[[str], object] = sys.stdout.write,
    count: Callable[[dict[str, Any]], int] | None = None,
    now: Callable[[], float] = time.time,
) -> int:
    """Write `results/summary/rees46-volume.md` from a replay run's folder and two counts of the stream."""
    try:
        folder = latest_run(repo_root, run_id)
        meta = json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))
        if count is None:
            call = events.es_caller("shop_tools", events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"))

            def count(query: dict[str, Any]) -> int:
                response = call("POST", f"/{events.STREAM}/_count", {"query": query})
                if response.status != 200:
                    raise ReplayError(f"counting events answered HTTP {response.status}")
                return int(response.body["count"])

        run_events = count({"term": {"labels.run_id": meta["run_id"]}})
        all_rees46 = count({"term": {"source": rees46_reader.SOURCE}})
    except (ReplayError, events.EventsError, OSError, ValueError, KeyError) as error:
        write(f"shop replay summary: {error}\n")
        return 1
    figures = volume_figures(meta, read_samples(folder))
    if (folder / CHECKPOINT_FILE).is_file():
        meta["max_rate_last"] = load_checkpoint(folder).max_rate
    text = render_summary(meta, figures, run_events, all_rees46, stamp(now())[:16].replace("T", " ") + " UTC")
    path = repo_root / SUMMARY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    write(
        f"{SUMMARY_FILE.as_posix()} written: run {meta['run_id']}, {run_events:,} events of the run and "
        f"{all_rees46:,} rees46 events in the stream.\n"
    )
    return 0
