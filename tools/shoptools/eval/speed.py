"""`shop eval speed`: the reported speed (E3) and the outage run (E7), protocol §7 (Tasks 8.4, 8.5).

Reads the folders of finished `speed` and `outage` runs (`run.json`, `requests.csv`) and the run's search
events (`took_ms`, engine). A run on a changed working copy, on another profile or measured twice is refused.
"""

from __future__ import annotations

import bisect
import csv
import json
import statistics
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import events, request_log, snapshot
from shoptools.shoppers_run import SEARCH_ROW

SUMMARY_FILE = Path("results") / "summary" / "speed.md"
FALLBACK = "odoo_fallback"
TARGET_MS = 1000  # search page, p95 (docs/ai/04 §11.3)
PAGE = 10_000  # events read at once; a run has about 2,500 searches


class SpeedError(RuntimeError):
    """The runs cannot be reported; the message says why."""


@dataclass(frozen=True)
class SearchEvent:
    time: datetime
    engine: str
    took_ms: int | None


@dataclass(frozen=True)
class SpeedRun:
    run_id: str
    stream: str
    git: str
    warmup_s: int
    run_time_s: int
    clock: Clock
    requests: list[request_log.LoggedRequest]
    outage: dict[str, Any] | None
    meta: dict[str, Any]

    def window(self, start_s: float, end_s: float) -> dict[str, request_log.WindowRow]:
        return {row.name: row for row in request_log.window_rows(self.requests, start_s, end_s)}

    def offset(self, moment: datetime) -> float:
        return self.clock.offset(moment)


def parse_moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


@dataclass(frozen=True)
class Clock:
    """The two clocks of a run. The elapsed time of the shoppers comes from the monotonic clock of the Linux
    virtual machine, which runs a few percent slow on the measuring laptop; the wall clock is corrected in
    small steps. Each logged request has both, so a moment is converted between its two neighbours."""

    walls: list[float]
    offsets: list[float]

    def offset(self, moment: datetime) -> float:
        wall = moment.timestamp()
        after = min(max(bisect.bisect_left(self.walls, wall), 1), len(self.walls) - 1)
        w0, w1 = self.walls[after - 1], self.walls[after]
        o0, o1 = self.offsets[after - 1], self.offsets[after]
        if wall < w0 or wall > w1 or w1 == w0:  # outside the log
            return o0 + wall - w0 if wall < w0 else o1 + wall - w1
        return o0 + (wall - w0) / (w1 - w0) * (o1 - o0)

    @property
    def slowness(self) -> float:
        """Wall-clock seconds per second of the shoppers' clock: 1.05 = the times shown are 5 % too short."""
        return (self.walls[-1] - self.walls[0]) / (self.offsets[-1] - self.offsets[0])


def read_clock(path: Path) -> Clock:
    with path.open(encoding="utf-8", newline="") as handle:
        ends = [
            (float(row["offset_s"]) + float(row["response_ms"]) / 1000, parse_moment(row["ended_at"]))
            for row in csv.DictReader(handle)
        ]
    ends.sort()
    walls: list[float] = []
    offsets: list[float] = []
    for offset, moment in ends:
        wall = moment.timestamp()
        if not walls or (wall > walls[-1] and offset > offsets[-1]):  # the wall clock can step back
            walls.append(wall)
            offsets.append(offset)
    if len(walls) < 2:
        raise SpeedError(f"{path} has too few requests")
    return Clock(walls, offsets)


def read_run(repo_root: Path, run_id: str, profile: str) -> SpeedRun:
    folder = repo_root / "results" / run_id
    try:
        meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        found = meta["config"]["profile"]
        if found["name"] != profile:
            raise SpeedError(f"{run_id} is a run of the profile {found['name']!r}, not {profile!r}")
        if meta["git_dirty"]:
            raise SpeedError(f"{run_id} ran on a changed working copy: it cannot be reported")
        return SpeedRun(
            run_id=run_id,
            stream=meta["config"]["traffic_stream"],
            git=meta["git_sha"],
            warmup_s=found["warmup_s"],
            run_time_s=found["run_time_s"],
            clock=read_clock(folder / request_log.FILE_NAME),
            requests=request_log.read_requests(folder / request_log.FILE_NAME),
            outage=meta.get("outage"),
            meta=meta,
        )
    except (OSError, ValueError, KeyError, request_log.RequestLogError) as error:
        raise SpeedError(f"no readable run in {folder}: {error!r}") from error


def read_searches(es: events.EsCall, run_id: str) -> list[SearchEvent]:
    """The first search pages of the run in the event store, by time."""
    query = {
        "bool": {
            "filter": [
                {"term": {"labels.run_id": run_id}},
                {"term": {"event.type": "search"}},
                {"term": {"search.page": 1}},
            ]
        }
    }
    answer = es(
        "POST",
        f"/{events.STREAM}/_search",
        {
            "size": PAGE,
            "query": query,
            "sort": [{"@timestamp": "asc"}],
            "_source": ["@timestamp", "search.engine", "search.took_ms"],
        },
    )
    if answer.status != 200 or answer.body.get("timed_out") or answer.body["_shards"]["failed"]:
        raise SpeedError(f"Elasticsearch gave no complete answer for {run_id}: HTTP {answer.status}")
    hits = answer.body["hits"]["hits"]
    if len(hits) == PAGE:
        raise SpeedError(f"{run_id} has more than {PAGE} searches")
    return [
        SearchEvent(
            parse_moment(hit["_source"]["@timestamp"]),
            hit["_source"]["search"]["engine"],
            hit["_source"]["search"].get("took_ms"),
        )
        for hit in hits
    ]


def inside(run: SpeedRun, found: Sequence[SearchEvent], start_s: float, end_s: float) -> list[SearchEvent]:
    return [event for event in found if start_s <= run.offset(event.time) < end_s]


def took_p95(found: Sequence[SearchEvent]) -> int | None:
    values = sorted(event.took_ms for event in found if event.took_ms is not None)
    return int(request_log.percentile(values, 0.95)) if values else None


def _ms(value: float | None) -> str:
    return "–" if value is None else f"{value:,.0f}"


def render_speed(runs: Sequence[SpeedRun], searches: Sequence[Sequence[SearchEvent]]) -> list[str]:
    lines = [
        "## Speed (E3)",
        "",
        f"{len(runs)} repetitions, 50 simulated shoppers, {runs[0].run_time_s // 60} minutes measured after "
        f"a warm-up of {runs[0].warmup_s // 60} minutes. Page times are measured by the shoppers (Locust); "
        "`took_ms` is Elasticsearch's own time, from the search events. "
        f"Target: search page p95 under {TARGET_MS:,} ms.",
        "",
        "| Run | Traffic | Search pages | p50 (ms) | p95 (ms) | p99 (ms) | All pages p95 (ms) "
        "| Elasticsearch p95 (ms) | Searches answered by Odoo's fallback | Failed requests |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    columns: list[list[float]] = [[], [], [], [], []]
    failed = total = 0
    for run, found in zip(runs, searches, strict=True):
        rows = run.window(run.warmup_s, run.warmup_s + run.run_time_s)
        page, everything = rows[SEARCH_ROW], rows[request_log.AGGREGATED]
        measured = inside(run, found, run.warmup_s, run.warmup_s + run.run_time_s)
        took = took_p95(measured)
        if took is None:
            raise SpeedError(f"{run.run_id} has no search event with a time")
        values = (page.p50_ms, page.p95_ms, page.p99_ms, everything.p95_ms, took)
        for column, value in zip(columns, values, strict=True):
            column.append(value)
        failed += everything.failures
        total += everything.requests
        fallbacks = sum(event.engine == FALLBACK for event in measured)
        lines.append(
            f"| `{run.run_id}` | {run.stream} | {page.requests:,} | "
            + " | ".join(_ms(value) for value in values)
            + f" | {fallbacks} of {len(measured):,} | {everything.failures} of {everything.requests:,} |"
        )
    spans = [f"**{_ms(statistics.fmean(c))}** ({_ms(min(c))}–{_ms(max(c))})" for c in columns]
    slowness = [run.clock.slowness for run in runs]
    corrected = [value * slow for value, slow in zip(columns[1], slowness, strict=True)]
    met = "met" if max(corrected) < TARGET_MS else "missed"
    lines += [
        "| **Mean (range)** | | | " + " | ".join(spans) + f" | | {failed} of {total:,} |",
        "",
        "**Clock error.** The clock of the Linux virtual machine, which times the shoppers and the shop, ran "
        f"{min(slowness) - 1:.1%} to {max(slowness) - 1:.1%} slower than the computer's wall clock, so every "
        "time above is too short by about that much. Corrected search page p95: "
        f"**{_ms(statistics.fmean(corrected))} ms** ({_ms(min(corrected))}–{_ms(max(corrected))}).",
        "",
        f"Target {met}, clock error included, in {'every' if met == 'met' else 'at least one'} repetition.",
        "",
    ]
    return lines


def render_outage(run: SpeedRun, found: Sequence[SearchEvent]) -> list[str]:
    record = run.outage
    if not record or record["problem"] or "answers_again" not in record["times"]:
        raise SpeedError(f"{run.run_id} has no complete outage: {record and record['problem']}")
    times = {name: run.offset(parse_moment(text)) for name, text in record["times"].items()}
    stop, back = times["stop_requested"], times["answers_again"]
    end = run.warmup_s + run.run_time_s
    if not run.warmup_s < stop < back < end:
        raise SpeedError(f"{run.run_id}: the outage is not inside the measured time")
    lines = [
        "## Elasticsearch outage (E7)",
        "",
        f"Run `{run.run_id}` ({run.stream}): the same traffic, with Elasticsearch stopped at minute "
        f"{(stop - run.warmup_s) / 60:.1f} of the measured time and started again at minute "
        f"{(times['start_requested'] - run.warmup_s) / 60:.1f}. It answered again {back - stop:.0f} s after "
        "the stop. Minutes and seconds are on the shoppers' clock, "
        f"{run.clock.slowness - 1:.1%} slow in this run. Target: no failed request.",
        "",
        "| Part | Seconds | Search pages | p50 (ms) | p95 (ms) | Failed requests | Searches by engine |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for name, start_s, end_s in (
        ("Before", run.warmup_s, stop),
        ("During (until Elasticsearch answers)", stop, back),
        ("After", back, end),
    ):
        rows = run.window(start_s, end_s)
        page, everything = rows[SEARCH_ROW], rows[request_log.AGGREGATED]
        engines = Counter(event.engine for event in inside(run, found, start_s, end_s))
        lines.append(
            f"| {name} | {end_s - start_s:.0f} | {page.requests:,} | {_ms(page.p50_ms)} | {_ms(page.p95_ms)} "
            f"| {everything.failures} of {everything.requests:,} "
            f"| {', '.join(f'{engine} {count:,}' for engine, count in engines.most_common()) or '–'} |"
        )
    fallbacks = [run.offset(event.time) for event in found if event.engine == FALLBACK]
    last = max((offset for offset in fallbacks if offset >= stop), default=None)
    lines += [
        "",
        "No search was answered by Odoo's fallback."
        if last is None
        else "The last search answered by Odoo's fallback came "
        + (
            f"{last - back:.1f} s after Elasticsearch answered again: every worker's circuit breaker was "
            "closed by then."
            if last > back
            else "before Elasticsearch answered again."
        ),
        "",
        f"Search events of the whole run: {len(found):,}; search pages answered: "
        f"{sum(r.name == SEARCH_ROW and not r.failed for r in run.requests):,}. "
        "Events logged during the outage wait in Odoo and are sent afterwards.",
        "",
    ]
    return lines


def run_speed(
    repo_root: Path,
    run_ids: Sequence[str],
    outage_id: str | None = None,
    es: events.EsCall | None = None,
    git_sha: Callable[[Path], str] = snapshot.git_sha,
) -> int:
    try:
        runs = [read_run(repo_root, run_id, "speed") for run_id in run_ids]
        if len({run.stream for run in runs}) != len(runs):
            raise SpeedError("two repetitions have the same traffic")
        es = es or events.es_caller("shop_tools", events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"))
        lines = render_speed(runs, [read_searches(es, run.run_id) for run in runs])
        if outage_id:
            broken = read_run(repo_root, outage_id, "outage")
            lines += render_outage(broken, read_searches(es, outage_id))
    except (SpeedError, events.EventsError) as error:
        print(f"shop eval speed: {error}", file=sys.stderr)
        return 1
    git = git_sha(repo_root)
    command = f"uv run shop eval speed --runs {' '.join(run_ids)}"
    command += f" --outage {outage_id}" if outage_id else ""
    setup, machine = runs[0].meta["shop_setup"], runs[0].meta["machine"]
    text = "\n".join(
        [
            "# Speed of the shop, and an Elasticsearch outage",
            "",
            f"Generated by `{command}` (git {git}). Never edited by hand.",
            "",
            f"Runs at git {', '.join(sorted({run.git[:7] for run in runs}))}; {setup['odoo_workers']} Odoo "
            f"workers; memory limits (MB) {setup['memory_limits_mb']}; machine: {machine['os']}, "
            f"{machine['cpu_count']} processors, {machine['ram_gb']} GB. The shoppers run on the same laptop "
            "as the shop. Stock levels and shoppers are synthetic. "
            "Definitions: `docs/evaluation/protocol.md` §7.",
            "",
            *lines,
        ]
    )
    print(text)
    if git.endswith("-dirty") or git == "unknown":
        print("Summary not written: a reported result needs a clean commit.", file=sys.stderr)
        return 0
    path = repo_root / SUMMARY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"Table: {SUMMARY_FILE.as_posix()}")
    return 0
