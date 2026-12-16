"""`shop shoppers watch-db`: sample what Odoo's database sessions wait on during a load run.

Written for the 4-worker stall of Task 5.3 (docs/progress/STATUS.md): with Odoo `--workers=4` all HTTP workers
were killed by Odoo's 120 s watchdog (`WorkerHTTP (<pid>) timeout after 120s`, process_timeout in
.odoo-src/odoo/service/server.py), and the Odoo log does not say what they were doing.

Every `interval` seconds, one `psql` loop inside the `db` container (one extra connection at a time) prints a
JSON line with:
- the non-idle sessions of Odoo (`application_name` is `odoo-<pid>`, the `db_app_name` default of Odoo 19, so
  each session names its Odoo worker process): state, wait event, transaction and query ages, the sessions
  blocking it (`pg_blocking_pids`), and the start of its SQL with every literal replaced by `?` (no search
  terms, addresses or emails are kept);
- the lock requests not granted (`pg_locks`), with the table name;
- the number of idle Odoo sessions.

Stack dumps: when an Odoo session has been in one transaction for `dump_after_s` seconds, or the shop's
`/web/health` route has not answered twice in a row, the Odoo worker processes are sent SIGQUIT. The prefork
master installs Odoo's `dumpstacks` handler for SIGQUIT before forking its workers (`PreforkServer.start`),
and `Worker.start` does not reset it, so each worker logs its Python stack and goes on: nothing is killed.
At most one round of dumps per minute. An Odoo 19 worker serves requests in a `workthread` (`Worker._runloop`)
while its main thread runs the handler, so the stack of a request blocked in a database call is logged too
(checked 2026-12-16: a resting worker logged both threads and kept running).

Outputs (git-ignored): `results/pgwatch-<UTC time>/samples.jsonl`, `summary.txt`, `run.json`. The Odoo log of
the same period (with the stack dumps) is read with `docker compose logs odoo --since ...`.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from shoptools import snapshot, stack
from shoptools.envfile import parse_env

DB_USER = "odoo"
QUERY_CHARS = 300
HEALTH_EVERY_S = 10
HEALTH_TIMEOUT_S = 5
DUMP_COOLDOWN_S = 60
ODOO_APP = re.compile(r"^odoo-(\d+)$")
_STRING_LITERAL = re.compile(r"(?:E|e)?'(?:[^']|'')*'")
_NUMBER = re.compile(r"(?<![\w$.])-?\d+(?:\.\d+)?\b")
_SPACES = re.compile(r"\s+")
_DB_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

SAMPLE_SQL = """
select json_build_object(
  't', to_char(clock_timestamp() at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
  'idle', (select count(*) from pg_stat_activity
           where application_name like 'odoo-%' and state = 'idle'),
  'sessions', coalesce((select json_agg(json_build_object(
      'pid', a.pid, 'app', a.application_name, 'state', a.state,
      'wait_type', a.wait_event_type, 'wait', a.wait_event,
      'xact_s', round(extract(epoch from clock_timestamp() - a.xact_start)::numeric, 1),
      'query_s', round(extract(epoch from clock_timestamp() - a.query_start)::numeric, 1),
      'blocked_by', pg_blocking_pids(a.pid),
      'query', left(a.query, 2000)) order by a.xact_start)
    from pg_stat_activity a
    where a.application_name like 'odoo-%' and a.state <> 'idle' and a.pid <> pg_backend_pid()), '[]'),
  'locks', coalesce((select json_agg(json_build_object(
      'pid', l.pid, 'type', l.locktype, 'mode', l.mode, 'relation', l.relation::regclass::text))
    from pg_locks l where not l.granted), '[]'))
"""


class WatchError(Exception):
    pass


def scrub_query(text: str) -> str:
    """The SQL shape only: literals become `?`, whitespace is collapsed, the text is cut."""
    text = _STRING_LITERAL.sub("?", text)
    text = _NUMBER.sub("?", text)
    text = _SPACES.sub(" ", text).strip()
    return text if len(text) <= QUERY_CHARS else text[: QUERY_CHARS - 1] + "…"


def odoo_pid(application_name: str) -> int | None:
    match = ODOO_APP.match(application_name or "")
    return int(match.group(1)) if match else None


def parse_sample(line: str) -> dict[str, Any] | None:
    """One psql output line as a sample with scrubbed SQL; None for anything else (psql notices)."""
    try:
        sample = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(sample, dict) or "t" not in sample or "sessions" not in sample:
        return None
    for session in sample["sessions"]:
        session["query"] = scrub_query(session.get("query") or "")
        session["odoo_pid"] = odoo_pid(session.get("app", ""))
    return sample


def long_transactions(sample: dict[str, Any], min_age_s: float) -> list[int]:
    """Odoo process IDs whose session has been in one transaction for at least `min_age_s`."""
    pids = {
        session["odoo_pid"]
        for session in sample["sessions"]
        if session.get("odoo_pid") is not None and (session.get("xact_s") or 0) >= min_age_s
    }
    return sorted(pids)


def watch_command(repo_root: Path, db_name: str, interval_s: int, samples: int) -> list[str]:
    """A bounded psql loop in the db container: it stops by itself even if this process is killed."""
    loop = (
        'i=0; while [ "$i" -lt "$PGW_N" ]; do '
        'psql -XAtq -v ON_ERROR_STOP=1 -U "$PGW_USER" -d "$PGW_DB" -c "$PGW_SQL" || exit 1; '
        'i=$((i+1)); sleep "$PGW_INTERVAL"; done'
    )
    return stack.compose_command(
        repo_root,
        "exec",
        "-T",
        "-e",
        f"PGW_N={samples}",
        "-e",
        f"PGW_USER={DB_USER}",
        "-e",
        f"PGW_DB={db_name}",
        "-e",
        f"PGW_INTERVAL={interval_s}",
        "-e",
        f"PGW_SQL={SAMPLE_SQL}",
        "db",
        "sh",
        "-c",
        loop,
    )


def dump_command(repo_root: Path, pids: Sequence[int]) -> list[str]:
    """SIGQUIT to Odoo worker processes: Odoo logs their stacks (`dumpstacks`) and they go on."""
    return stack.compose_command(
        repo_root, "exec", "-T", "odoo", "sh", "-c", "kill -QUIT " + " ".join(str(int(pid)) for pid in pids)
    )


@dataclass
class Summary:
    samples: int = 0
    first: str = ""
    last: str = ""
    max_active: int = 0
    max_waiting: int = 0
    health_failures: int = 0
    dumps: list[str] = field(default_factory=list)
    wait_events: Counter[str] = field(default_factory=Counter)
    lock_waits: Counter[str] = field(default_factory=Counter)
    blockers: Counter[str] = field(default_factory=Counter)
    longest: dict[str, Any] = field(default_factory=dict)


def summarise(samples: Iterable[dict[str, Any]]) -> Summary:
    summary = Summary()
    for sample in samples:
        if "sessions" not in sample:
            if sample.get("health") == "failed":
                summary.health_failures += 1
            if "dump" in sample:
                summary.dumps.append(f"{sample['t']} pids {sample['dump']}")
            continue
        summary.samples += 1
        summary.first = summary.first or sample["t"]
        summary.last = sample["t"]
        sessions = sample["sessions"]
        by_pid = {session["pid"]: session for session in sessions}
        summary.max_active = max(summary.max_active, sum(s["state"] == "active" for s in sessions))
        waiting = [s for s in sessions if s.get("blocked_by")]
        summary.max_waiting = max(summary.max_waiting, len(waiting))
        for session in sessions:
            if session.get("wait_type"):
                summary.wait_events[f"{session['state']} / {session['wait_type']}:{session['wait']}"] += 1
            if (session.get("xact_s") or 0) > (summary.longest.get("xact_s") or 0):
                summary.longest = {**session, "t": sample["t"]}
            for blocker_pid in session.get("blocked_by") or []:
                blocker = by_pid.get(blocker_pid)
                shape = f"[{blocker['state']}] {blocker['query']}" if blocker else "(not an Odoo session)"
                summary.blockers[f"{session['query']}\n      blocked by {shape}"] += 1
        for lock in sample.get("locks") or []:
            summary.lock_waits[f"{lock['type']} {lock['mode']} {lock.get('relation') or ''}".strip()] += 1
    return summary


def render_summary(summary: Summary, interval_s: int) -> str:
    lines = [
        f"{summary.samples} samples every {interval_s} s, {summary.first} to {summary.last} (UTC)",
        f"Odoo sessions running SQL at once: max {summary.max_active}; waiting on a lock at once: "
        f"max {summary.max_waiting}",
        f"/web/health failures: {summary.health_failures}; stack dumps: {len(summary.dumps)}",
    ]
    lines += [f"  dump {dump}" for dump in summary.dumps]
    if summary.longest:
        longest = summary.longest
        lines.append(
            f"Longest transaction: {longest['xact_s']} s at {longest['t']} ({longest.get('app')}, "
            f"{longest['state']}, wait {longest.get('wait_type')}:{longest.get('wait')}): {longest['query']}"
        )
    for title, counter in (
        ("Wait events (session-samples)", summary.wait_events),
        ("Lock requests not granted (samples)", summary.lock_waits),
        ("Who waits on whom (session-samples)", summary.blockers),
    ):
        lines.append(f"{title}:" if counter else f"{title}: none")
        lines += [f"  {count:5d}  {text}" for text, count in counter.most_common(8)]
    return "\n".join(lines) + "\n"


def _health(url: str = stack.ODOO_URL) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/web/health", timeout=HEALTH_TIMEOUT_S) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


@dataclass
class Environment:
    """What a watch talks to; tests replace it with fakes."""

    open_lines: Callable[[list[str]], Iterator[str]] = lambda command: _stream(command)
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    health: Callable[[], bool] = _health
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    clock: Callable[[], float] = time.monotonic


def _stream(command: list[str]) -> Iterator[str]:
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8") as process:
        assert process.stdout is not None
        yield from process.stdout
    if process.returncode:
        raise WatchError(f"the psql loop in the db container stopped with exit code {process.returncode}")


def _db_name(repo_root: Path) -> str:
    env_file = repo_root / ".env"
    if not env_file.is_file():
        raise WatchError(".env is missing. Create it with `uv run shop env init`.")
    name = parse_env(env_file.read_text(encoding="utf-8")).get("ODOO_DB_NAME", "")
    if not _DB_NAME.match(name):
        raise WatchError("ODOO_DB_NAME in .env is missing or not a plain database name.")
    return name


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def watch(
    repo_root: Path,
    seconds: int,
    interval_s: int = 2,
    dump_after_s: float = 45,
    env: Environment | None = None,
    out: TextIO = sys.stdout,
) -> int:
    env = env or Environment()
    try:
        db_name = _db_name(repo_root)
    except WatchError as error:
        print(f"shop shoppers watch-db: {error}", file=sys.stderr)
        return 1
    started_at = env.now()
    run_id = f"pgwatch-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    folder = repo_root / "results" / run_id
    folder.mkdir(parents=True, exist_ok=False)
    samples_count = max(1, seconds // interval_s)
    print(f"{run_id}: {samples_count} samples every {interval_s} s; Ctrl+C stops early", file=out, flush=True)

    kept: list[dict[str, Any]] = []
    health_misses = 0
    last_health = last_dump = -1e9
    error = ""
    with (folder / "samples.jsonl").open("w", encoding="utf-8") as samples_file:

        def keep(record: dict[str, Any]) -> None:
            kept.append(record)
            samples_file.write(json.dumps(record) + "\n")
            samples_file.flush()

        try:
            for line in env.open_lines(watch_command(repo_root, db_name, interval_s, samples_count)):
                sample = parse_sample(line)
                if sample is None:
                    continue
                keep(sample)
                stuck = long_transactions(sample, dump_after_s)
                if env.clock() - last_health >= HEALTH_EVERY_S:
                    last_health = env.clock()
                    if env.health():
                        health_misses = 0
                    else:
                        health_misses += 1
                        keep({"t": _stamp(env.now()), "health": "failed"})
                if health_misses >= 2:
                    stuck = sorted(
                        {s["odoo_pid"] for s in sample["sessions"] if s.get("odoo_pid")} | set(stuck)
                    )
                if stuck and env.clock() - last_dump >= DUMP_COOLDOWN_S:
                    last_dump = env.clock()
                    env.run(dump_command(repo_root, stuck), check=False, capture_output=True, text=True)
                    keep({"t": _stamp(env.now()), "dump": stuck})
        except KeyboardInterrupt:
            error = "stopped early (Ctrl+C)"
        except WatchError as stopped:
            error = str(stopped)

    ended_at = env.now()
    summary = summarise(kept)
    text = render_summary(summary, interval_s)
    (folder / "summary.txt").write_text(text, encoding="utf-8")
    git = snapshot.git_sha(repo_root)
    meta = {
        "run_id": run_id,
        "kind": "pgwatch",
        "git_sha": git.removesuffix("-dirty"),
        "git_dirty": git.endswith("-dirty"),
        "command": f"uv run shop shoppers watch-db --seconds {seconds} --interval {interval_s} "
        f"--dump-after {dump_after_s:g}",
        "config": {"seconds": seconds, "interval_s": interval_s, "dump_after_s": dump_after_s},
        "started_at": _stamp(started_at),
        "ended_at": _stamp(ended_at),
        "note": error,
    }
    (folder / "run.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(text, end="", file=out)
    print(
        f"Folder: results/{run_id}/. Odoo log of the period: "
        f"docker compose logs odoo --since {_stamp(started_at)} --until {_stamp(ended_at)}",
        file=out,
        flush=True,
    )
    if error:
        print(f"shop shoppers watch-db: {error}", file=sys.stderr)
        return 1
    return 0
