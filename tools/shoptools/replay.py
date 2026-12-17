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
  one has waited `FLUSH_SECONDS`. `--max-rate` caps the average events/s (each request waits until the
  previous ones fit under the cap). No refresh is asked for (`events.bulk_create(refresh=None)`).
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

Clock = Callable[[], float]
Sleep = Callable[[float], None]
Send = Callable[[Sequence[events.Event]], list[dict[str, Any]]]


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
    _batch: list[tuple[str, rees46_reader.ReplayRow, float]] = field(default_factory=list)
    _metrics_at: float = 0.0
    _metrics_sent: int = 0
    lag: float = 0.0

    def __post_init__(self) -> None:
        self.limit = RateLimit(self.checkpoint.max_rate)

    def run(self, rows: Iterable[tuple[str, rees46_reader.ReplayRow]]) -> bool:
        """Send every row; False when a stop was asked for before the end (the due events are still sent)."""
        for file_name, item in rows:
            if self.schedule is None:
                origin = self.origin or datetime.fromisoformat(self.checkpoint.start)
                self.schedule = Schedule(origin, self.clock(), self.checkpoint.speed)
                self._metrics_at = self.clock()
            due = self.schedule.due(item.event_time)
            if not self._wait_until(due):
                break
            item.event["@timestamp"] = stamp(due)
            self._batch.append((file_name, item, due))
            if len(self._batch) >= self.checkpoint.batch:
                self.flush()
            self._metrics()
        self.flush()
        self._metrics(force=True)
        return not self.stop.requested

    def _wait_until(self, due: float) -> bool:
        """Sleep until `due`, sending the waiting events when their time is up; False on a stop request."""
        while True:
            if self.stop.requested:
                return False
            now = self.clock()
            if self._batch and now >= self._batch[0][2] + FLUSH_SECONDS:
                self.flush()
                continue
            if now >= due:
                return True
            until = min(due, self._batch[0][2] + FLUSH_SECONDS) if self._batch else due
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
        self._send_with_retries([item for _, item, _ in batch])
        self.limit.sent(len(batch), self.clock())
        file_name, last, _ = batch[-1]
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
        with refused_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")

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
        )
        try:
            finished = engine.run(rows_of(repo_root, files, checkpoint, secret, stats))
            checkpoint.finished = finished
            if not finished:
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
