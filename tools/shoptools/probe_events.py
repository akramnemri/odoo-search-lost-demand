"""`uv run shop probe events [--count 200]`: how long a shop event takes to become searchable (FR6, Task 4.6).

Protocol (docs/ai/04_DATA_SEARCH_EVALUATION.md §11.4): `--count` shop searches, one at a time, each for a
unique query word, sent over HTTP to the shop page (`GET /shop?search=<word>`) like a shopper's, so they take
the whole event path: the page, the outbox, the woken job and Elasticsearch (ADR-008). The requests carry the
load-test key with `X-Lost-Demand-Traffic: probe` and `X-Lost-Demand-Run: <run id>`, so their events are
`traffic: probe` (left out of the dashboards) and carry `labels.run_id`. They keep one shop session (cookie),
like one shopper. After each request the probe searches the event stream (`GET shop-events/_search`, as
`shop_tools`, read only) every 200 ms until the event of that word is found.

Delay = from just before the request is sent until the first search that finds the event, both on this
machine's clock (supervisor, 2026-12-04): `@timestamp` comes from the Odoo container's clock, which may differ
from Windows' (0.4 s seen in Task 4.1). It is an upper bound: it includes the page itself. Also recorded: the
page time and `@timestamp` → `event.ingested` (both written on Docker's clock). "Visible in Kibana" adds the
dashboards' refresh interval (5 s) to the searchable delay.

Query words are letters only (`probe` + 12 random lowercase letters): the module's masking and normalization
keep them as they are. A few warm-up searches come first (Elasticsearch may be cold, and the shop then answers
with its fallback); they are recorded, not counted. An event not found within `--timeout` seconds counts as a
timeout, never dropped. The events stay in the stream (`traffic: probe`).

Outputs: `results/probe-events-<UTC time>/run.json` and `observations.json` (git-ignored), and the table
`results/summary/freshness-events.md`.
"""

from __future__ import annotations

import http.cookiejar
import json
import platform
import secrets
import string
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import events, snapshot, stack
from shoptools.envfile import parse_env
from shoptools.probe import Get, ProbeError, _write_text, es_getter, nearest_rank

POLL_SECONDS = 0.2
TARGET_SECONDS = 10.0  # event searchable (04 §11.4)
KIBANA_REFRESH_SECONDS = 5.0  # auto-refresh of the dashboards (Task 4.5)
WARMUP = 5
WORD_PREFIX = "probe"
WORD_LETTERS = 12
PAGE_TIMEOUT_SECONDS = 30.0
SUMMARY_FILE = Path("results") / "summary" / "freshness-events.md"

KEY_HEADER = "X-Lost-Demand-Key"
TRAFFIC_HEADER = "X-Lost-Demand-Traffic"
RUN_HEADER = "X-Lost-Demand-Run"
ENGINE_USED_HEADER = "X-Lost-Demand-Engine-Used"
LOAD_TEST_KEY = "LOAD_TEST_KEY"


@dataclass
class PageAnswer:
    status: int
    engine: str | None  # X-Lost-Demand-Engine-Used


@dataclass
class Observation:
    word: str
    page_seconds: float  # the shop request alone
    engine: str | None
    delay_seconds: float | None  # request sent → event found; None: not found within the timeout
    ingest_seconds: float | None  # @timestamp → event.ingested (Docker's clock)


Search = Callable[[str], PageAnswer]


def query_word(choose: Callable[[str], str] = secrets.choice) -> str:
    """A unique query word: letters only, so masking and normalization leave it unchanged."""
    return WORD_PREFIX + "".join(choose(string.ascii_lowercase) for _ in range(WORD_LETTERS))


def shop_searcher(key: str, run_id: str, base_url: str = stack.ODOO_URL) -> Search:
    """Shop searches as `traffic: probe`, in one session (cookie kept between requests)."""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    headers = {
        "User-Agent": "shoptools-probe-events",
        KEY_HEADER: key,
        TRAFFIC_HEADER: "probe",
        RUN_HEADER: run_id,
    }

    def search(word: str) -> PageAnswer:
        url = f"{base_url}/shop?{urllib.parse.urlencode({'search': word})}"
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=PAGE_TIMEOUT_SECONDS) as r:
                r.read()
                return PageAnswer(r.status, r.headers.get(ENGINE_USED_HEADER))
        except urllib.error.HTTPError as error:
            return PageAnswer(error.code, None)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ProbeError(f"the shop at {base_url} did not answer ({error}): `uv run shop up`") from error

    return search


def event_of(get: Get, word: str) -> dict[str, Any] | None:
    """The stored search event of `word` once it is searchable, else None."""
    query = urllib.parse.urlencode(
        {
            "q": f'search.query_normalized:"{word}"',
            "_source_includes": "@timestamp,event.ingested,traffic,labels.run_id",
            "size": 1,
        }
    )
    response = get(f"{events.STREAM}/_search?{query}")
    if response is None or response.status != 200:
        return None
    hits = response.json().get("hits", {}).get("hits", [])
    return hits[0]["_source"] if hits else None


def parse_time(value: Any) -> datetime | None:
    """An Elasticsearch date (ISO 8601, `Z`, up to nanoseconds) as an aware datetime."""
    if not isinstance(value, str) or not value:
        return None
    text = value.replace("Z", "+00:00")
    if "." in text:  # Python reads at most 6 fraction digits
        head, rest = text.split(".", 1)
        digits = "".join(c for c in rest if c.isdigit())
        text = f"{head}.{digits[:6].ljust(6, '0')}{rest[len(digits) :]}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def ingest_seconds(source: dict[str, Any]) -> float | None:
    happened = parse_time(source.get("@timestamp"))
    ingested = parse_time((source.get("event") or {}).get("ingested"))
    if happened is None or ingested is None:
        return None
    return round((ingested - happened).total_seconds(), 3)


def probe_one(
    search: Search,
    get: Get,
    word: str,
    timeout: float,
    run_id: str,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
) -> Observation:
    started = clock()
    answer = search(word)
    page = clock() - started
    if answer.status != 200:
        raise ProbeError(f"the shop answered HTTP {answer.status} to a probe search")
    if answer.engine is None:
        raise ProbeError(
            "the shop did not accept the load-test key (no engine header): check LOAD_TEST_KEY in .env and "
            "`docker compose up -d odoo`"
        )
    deadline = started + timeout
    while True:
        source = event_of(get, word)
        now = clock()
        if source is not None:
            if source.get("traffic") != "probe" or (source.get("labels") or {}).get("run_id") != run_id:
                raise ProbeError(
                    f"the event of {word!r} is not tagged traffic: probe with this run: is the load-test key "
                    "active in the odoo container?"
                )
            return Observation(
                word, round(page, 3), answer.engine, round(now - started, 3), ingest_seconds(source)
            )
        if now >= deadline:
            return Observation(word, round(page, 3), answer.engine, None, None)
        sleep(POLL_SECONDS)


def _rounded(value: float) -> float:
    return round(value, 2)


def summarize(observations: list[Observation]) -> dict[str, Any]:
    delays = [o.delay_seconds for o in observations if o.delay_seconds is not None]
    stats: dict[str, Any] = {"events": len(observations), "found": len(delays)}
    stats["timeouts"] = len(observations) - len(delays)
    for name, share in (("p50", 0.5), ("p95", 0.95)):
        stats[name] = _rounded(nearest_rank(delays, share)) if delays else None
    stats["max"] = _rounded(max(delays)) if delays else None
    stats["within_target"] = sum(1 for d in delays if d <= TARGET_SECONDS)
    stats["kibana_p95"] = _rounded(stats["p95"] + KIBANA_REFRESH_SECONDS) if delays else None
    pages = [o.page_seconds for o in observations]
    stats["page_p50"] = _rounded(nearest_rank(pages, 0.5)) if pages else None
    ingests = [o.ingest_seconds for o in observations if o.ingest_seconds is not None]
    stats["ingest_p50"] = _rounded(nearest_rank(ingests, 0.5)) if ingests else None
    stats["ingest_p95"] = _rounded(nearest_rank(ingests, 0.95)) if ingests else None
    stats["engines"] = dict(sorted(Counter(o.engine or "unknown" for o in observations).items()))
    return stats


def render_summary(meta: dict[str, Any], stats: dict[str, Any]) -> str:
    def cell(value: Any) -> str:
        return "–" if value is None else f"{value:.2f} s"

    git = meta["git"]
    short = git[:7] + ("-dirty" if git.endswith("-dirty") else "")
    engines = ", ".join(f"`{name}` {count}" for name, count in stats["engines"].items())
    return (
        "# Freshness of shop events (FR6)\n\n"
        "Generated by `uv run shop probe events` from run folder "
        f"`results/{meta['run_id']}/` (git {short}). Never edited by hand.\n\n"
        "What is measured: shop searches sent over HTTP one at a time (`traffic: probe`), each for a "
        "unique word; from just before the request is sent until a search on the event stream "
        "`shop-events` finds its event, polled every 0.2 s, both times on this machine's clock. This "
        'includes the page itself (an upper bound). "Visible in Kibana" adds the dashboards\' 5 s '
        "refresh. Target: event searchable < 10 s.\n\n"
        "| Events | Found | Timeouts | p50 | p95 | max | Within 10 s | Visible in Kibana, p95 + 5 s |\n"
        "|---:|---:|---:|---:|---:|---:|---:|---:|\n"
        f"| {stats['events']} | {stats['found']} | {stats['timeouts']} | {cell(stats['p50'])} | "
        f"{cell(stats['p95'])} | {cell(stats['max'])} | {stats['within_target']} | "
        f"{cell(stats['kibana_p95'])} |\n\n"
        f"Also recorded: page p50 {cell(stats['page_p50'])}; `@timestamp` → `event.ingested` "
        "(Docker's clock) "
        f"p50 {cell(stats['ingest_p50'])}, p95 {cell(stats['ingest_p95'])}; engines {engines}.\n\n"
        f"Run: {meta['start']}, {meta['warmup']} warm-up searches before (not counted), timeout "
        f"{meta['timeout']:.0f} s per event, database `{meta['database']}`, {meta['machine']}. Percentiles: "
        "nearest rank. The events stay in the stream with `traffic: probe` and this run's `labels.run_id`.\n"
    )


def load_test_key(repo_root: Path) -> str:
    env_file = repo_root / ".env"
    key = parse_env(env_file.read_text(encoding="utf-8")).get(LOAD_TEST_KEY, "") if env_file.is_file() else ""
    if not key:
        raise ProbeError(
            f".env has no {LOAD_TEST_KEY}: run `uv run shop env init`, then `docker compose up -d odoo`"
        )
    return key


def run_probe(
    repo_root: Path,
    count: int,
    timeout: float,
    write: Callable[[str], object] = sys.stdout.write,
    search: Search | None = None,
    get: Get | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    started_at = now()
    run_id = f"probe-events-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    try:
        env_file = repo_root / ".env"
        env = parse_env(env_file.read_text(encoding="utf-8")) if env_file.is_file() else {}
        database = env.get("ODOO_DB_NAME", "?")  # recorded only
        get = get or es_getter(repo_root)
        search = search or shop_searcher(load_test_key(repo_root), run_id)
        write(f"Warming up with {WARMUP} probe searches (not counted)...\n")
        warmup = [asdict(probe_one(search, get, query_word(), timeout, run_id)) for _ in range(WARMUP)]
        write(f"Probing {count} shop search events (run {run_id}, traffic: probe).\n")
        observations = []
        for number in range(1, count + 1):
            observation = probe_one(search, get, query_word(), timeout, run_id)
            observations.append(observation)
            shown = "timeout" if observation.delay_seconds is None else f"{observation.delay_seconds:.2f} s"
            write(f"  {number:>3} {observation.engine or '?':<15} {shown}\n")
    except ProbeError as error:
        write(f"shop probe events: {error}\n")
        return 1
    stats = summarize(observations)
    meta = {
        "kind": "probe-events",
        "run_id": run_id,
        "command": f"uv run shop probe events --count {count} --timeout {timeout:g}",
        "git": snapshot.git_sha(repo_root),
        "timeout": timeout,
        "poll_seconds": POLL_SECONDS,
        "warmup": WARMUP,
        "database": database,
        "stream": events.STREAM,
        "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "start": started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "warmup_observations": warmup,
        "stats": stats,
    }
    folder = repo_root / "results" / run_id
    _write_text(folder / "observations.json", json.dumps([asdict(o) for o in observations], indent=2) + "\n")
    _write_text(folder / "run.json", json.dumps(meta, indent=2) + "\n")
    _write_text(repo_root / SUMMARY_FILE, render_summary(meta, stats))
    write(
        f"p50 {stats['p50']} s, p95 {stats['p95']} s, max {stats['max']} s; {stats['timeouts']} timeouts. "
        f"Table: {SUMMARY_FILE.as_posix()}; run folder: results/{run_id}/\n"
    )
    return 0 if stats["timeouts"] == 0 else 1
