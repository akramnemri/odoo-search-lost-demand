"""`shop eval dashboards`: how long each Kibana dashboard takes to load (Task 8.0f, E5, protocol §7, D17).

Method: a real Chromium (Playwright, headless, 1920 x 1080), signed in to Kibana. Each load is a full page
load of the dashboard's URL, so Kibana's own start-up is included. Time = from the start of the navigation
until every panel that draws data says `data-render-complete="true"`, all of them being on the page. The
dashboards are loaded in rounds (0 to 7, then again), so a slow minute does not hit one dashboard only. One
load before the first round is thrown away: it fills the browser's cache with Kibana's files, as for a person
who used Kibana before. The browser has a normal profile on disk (temporary, new for each run), not a private
window: a private window cannot keep Kibana's compiled scripts, which costs 1 to 2 s at every load.

Each round also loads every dashboard over one hour of 2020, which holds no event: that time is Kibana's own
page, and the difference is what the data costs. It is shown beside the median and never subtracted from it.

The range is the last 30 days, or a fixed one (`--from`, `--to`) once the replayed events are older than that.

Playwright is no dependency of the project; run the command with it (its browser is installed by
`playwright install chromium`):

    uv run --with playwright==1.66.0 shop eval dashboards

Outputs: `results/dashboards-<UTC time>/run.json` (git-ignored) and, on a clean commit,
`results/summary/dashboard-load.md` (committed).
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import events, kibana_dashboards, odoo_setup, power, snapshot, stack
from shoptools.envfile import parse_env
from shoptools.eval import ndcg

TARGET_S = 5.0
LOADS = 5
LOAD_TIMEOUT_S = 90.0
POLL_MS = 50
SUMMARY_FILE = Path("results") / "summary" / "dashboard-load.md"
NOT_DRAWN = ("links",)  # the tab bar draws no data and has no render marker
EMPTY_RANGE = ("2020-01-01T00:00:00.000Z", "2020-01-01T01:00:00.000Z")
PROTOCOL_BOARDS = (5, 7)  # the ones protocol §7 names; the others are extra rows (D17)

# Seconds since the navigation started when all `expected` panels are drawn, else null.
READY = """(expected) => {
  const marks = [...document.querySelectorAll('[data-render-complete]')];
  const done = marks.every(mark => mark.getAttribute('data-render-complete') === 'true');
  const drawn = marks.length >= expected && done;
  return drawn ? performance.now() / 1000 : null;
}"""


class DashboardError(Exception):
    pass


@dataclass(frozen=True)
class Board:
    number: int
    id: str
    title: str
    panels: int  # panels that draw data


@dataclass(frozen=True)
class Row:
    number: int
    title: str
    loads: tuple[float, ...]
    empty: tuple[float, ...] = ()  # the same page over a range without events

    @property
    def median(self) -> float:
        return statistics.median(self.loads)

    @property
    def met(self) -> bool:
        return self.median < TARGET_S


def boards() -> list[Board]:
    found = []
    for number, build in enumerate(kibana_dashboards.DASHBOARDS):
        saved = kibana_dashboards.saved_dashboard(build())
        panels = json.loads(saved["attributes"]["panelsJSON"])
        drawn = sum(1 for panel in panels if panel["type"] not in NOT_DRAWN)
        found.append(Board(number, saved["id"], saved["attributes"]["title"], drawn))
    return found


def board_url(board: Board, start: str, end: str, load: int) -> str:
    # `r` changes at each load: without it the browser would only change the part after `#`, no page load.
    time_range = urllib.parse.quote(
        f"(refreshInterval:(pause:!t,value:60000),time:(from:'{start}',to:'{end}'))"
    )
    return f"{stack.KIBANA_URL}/app/dashboards?r={load}#/view/{board.id}?_g={time_range}"


def measure(
    all_boards: Sequence[Board],
    loads: int,
    load: Callable[[Board, int, bool], float],
    say: Callable[[str], None],
) -> list[Row]:
    """`load(board, number, empty range?)` -> seconds. One load is thrown away first."""
    load(all_boards[0], 0, False)
    seconds: dict[int, list[float]] = {board.number: [] for board in all_boards}
    empty: dict[int, list[float]] = {board.number: [] for board in all_boards}
    number = 0
    for turn in range(1, loads + 1):
        for board in all_boards:
            for found, no_data in ((seconds, False), (empty, True)):
                number += 1
                found[board.number].append(round(load(board, number, no_data), 2))
        latest = ", ".join(f"{board.number}: {seconds[board.number][-1]:.2f}" for board in all_boards)
        say(f"  round {turn} of {loads}: {latest}")
    return [
        Row(board.number, board.title, tuple(seconds[board.number]), tuple(empty[board.number]))
        for board in all_boards
    ]


def render(rows: Sequence[Row], meta: Mapping[str, Any]) -> str:
    lines = [
        "# Dashboard load time (E5)",
        "",
        f"Generated by `{meta['command']}` (git {meta['git'][:7]}), run `results/{meta['run_id']}/`. "
        "Never edited by hand.",
        "",
        f"Range: {meta['from']} to {meta['to']}; {meta['events']:,} events in the stream. "
        f"{meta['loads']} full page loads each, Kibana's start-up included, in rounds, after one load that "
        "is not counted. Browser with a normal profile. Time until every panel is drawn. "
        f"Target (protocol §7): median under {TARGET_S:g} s. Kibana memory "
        f"limit {meta['kibana_memory_mb']} MB. Machine: {meta['machine']}.",
        "",
        "| Dashboard | In the protocol | Loads (s) | Median (s) | Under 5 s | Median without data (s) |",
        "|---|---|---|---:|---|---:|",
    ]
    for row in rows:
        named = "named" if row.number in PROTOCOL_BOARDS else "extra row"
        values = ", ".join(f"{value:.2f}" for value in row.loads)
        lines.append(
            f"| {row.title} | {named} | {values} | {row.median:.2f} | {'yes' if row.met else '**no**'} | "
            f"{statistics.median(row.empty):.2f} |"
        )
    lines += ["", "Without data: the same page over one hour of 2020, so the time of Kibana's page itself."]
    return "\n".join(lines) + "\n"


def _browser_loader(
    repo_root: Path, start: str, end: str
) -> tuple[Callable[[Board, int, bool], float], Callable[[], None]]:
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as error:
        raise DashboardError(
            "Playwright is not here: `uv run --with playwright==1.66.0 shop eval dashboards`"
        ) from error
    env = parse_env((repo_root / ".env").read_text(encoding="utf-8"))
    # Windows may still hold a file of the profile just after the browser has closed.
    profile = tempfile.TemporaryDirectory(prefix="shop-dashboards-", ignore_cleanup_errors=True)
    playwright = sync_playwright().start()
    browser = playwright.chromium.launch_persistent_context(
        profile.name, headless=True, viewport={"width": 1920, "height": 1080}
    )

    def close() -> None:
        browser.close()
        playwright.stop()
        profile.cleanup()

    page = browser.new_page()
    try:
        page.goto(f"{stack.KIBANA_URL}/login", timeout=LOAD_TIMEOUT_S * 1000)
        page.fill('[data-test-subj="loginUsername"]', env["KIBANA_PERSONAL_USER"])
        page.fill('[data-test-subj="loginPassword"]', env["KIBANA_PERSONAL_PASSWORD"])
        page.click('[data-test-subj="loginSubmit"]')
        page.wait_for_url(lambda url: "/login" not in url, timeout=LOAD_TIMEOUT_S * 1000)
    except (Error, KeyError) as error:
        close()
        raise DashboardError(
            f"cannot sign in to Kibana ({type(error).__name__}): `uv run shop status`"
        ) from error

    def load(board: Board, number: int, no_data: bool) -> float:
        first, last = EMPTY_RANGE if no_data else (start, end)
        try:
            page.goto("about:blank")
            page.goto(
                board_url(board, first, last, number), wait_until="commit", timeout=LOAD_TIMEOUT_S * 1000
            )
            handle = page.wait_for_function(
                READY, arg=board.panels, polling=POLL_MS, timeout=LOAD_TIMEOUT_S * 1000
            )
            return float(handle.json_value())
        except Error as error:
            raise DashboardError(
                f"{board.title} not drawn after {LOAD_TIMEOUT_S:.0f} s ({type(error).__name__})"
            ) from error

    return load, close


def run_dashboards(repo_root: Path, start: str, end: str, loads: int = LOADS) -> int:
    started = datetime.now(UTC)
    try:
        if power.on_battery():
            raise DashboardError(power.UNPLUGGED)
        call = events.es_caller("shop_tools", events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"))
        stored = int(call("GET", f"/{events.STREAM}/_count").body["count"])
        limits = odoo_setup.memory_limits(repo_root, subprocess.run)
        load, close = _browser_loader(repo_root, start, end)
        try:
            print(
                f"{stored:,} events; {loads} rounds of {len(kibana_dashboards.DASHBOARDS)} dashboards",
                flush=True,
            )
            rows = measure(boards(), loads, load, lambda text: print(text, flush=True))
        finally:
            close()
    except (DashboardError, events.EventsError, odoo_setup.SetupReadError) as error:
        print(f"shop eval dashboards: {error}", file=sys.stderr)
        return 1
    git = snapshot.git_sha(repo_root)
    run_id = f"dashboards-{started.strftime('%Y%m%dT%H%M%SZ')}"
    meta = {
        "kind": "dashboards",
        "run_id": run_id,
        "command": "uv run --with playwright==1.66.0 shop eval dashboards "
        f"--from {start} --to {end} --loads {loads}",
        "git": git,
        "from": start,
        "to": end,
        "loads": loads,
        "events": stored,
        "kibana_memory_mb": limits.get("kibana", 0),
        "machine": ndcg._machine(repo_root),
        "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seconds": round(time.time() - started.timestamp(), 1),
        "rows": [asdict(row) for row in rows],
    }
    folder = repo_root / "results" / run_id
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    text = render(rows, meta)
    print(text)
    if git.endswith("-dirty") or git == "unknown":
        print("Summary not written: a reported result needs a clean commit.", file=sys.stderr)
        return 0
    (repo_root / SUMMARY_FILE).write_text(text, encoding="utf-8", newline="\n")
    print(f"Table: {SUMMARY_FILE.as_posix()}")
    return 0
