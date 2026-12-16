"""Tests of the database wait sampler (`shop shoppers watch-db`), with fakes for Docker and the shop."""

from __future__ import annotations

import io
import json
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from shoptools import pg_watch


def _session(pid: int, app: str, xact_s: float, query: str = "SELECT 1", **extra: Any) -> dict[str, Any]:
    return {
        "pid": pid,
        "app": app,
        "state": "active",
        "wait_type": None,
        "wait": None,
        "xact_s": xact_s,
        "query_s": xact_s,
        "blocked_by": [],
        "query": query,
        **extra,
    }


def _line(t: str, sessions: list[dict[str, Any]], locks: list[dict[str, Any]] | None = None) -> str:
    return json.dumps({"t": t, "idle": 3, "sessions": sessions, "locks": locks or []}) + "\n"


def test_scrub_query_keeps_the_shape_without_values() -> None:
    sql = """UPDATE "res_partner"  SET "email" = 'shopper-ab12@example.com', "street" = E'1 Main St'
             WHERE id IN (42, 7) AND amount > 12.50"""

    scrubbed = pg_watch.scrub_query(sql)

    assert scrubbed == 'UPDATE "res_partner" SET "email" = ?, "street" = ? WHERE id IN (?, ?) AND amount > ?'
    assert "example.com" not in scrubbed


def test_scrub_query_keeps_digits_inside_names_and_handles_doubled_quotes() -> None:
    assert pg_watch.scrub_query("SELECT res_partner_1.id FROM t WHERE name = 'it''s 4k'") == (
        "SELECT res_partner_1.id FROM t WHERE name = ?"
    )


def test_scrub_query_cuts_long_text() -> None:
    scrubbed = pg_watch.scrub_query("SELECT " + "x, " * 500)
    assert len(scrubbed) == pg_watch.QUERY_CHARS
    assert scrubbed.endswith("…")


def test_odoo_pid_reads_the_default_application_name() -> None:
    assert pg_watch.odoo_pid("odoo-1234") == 1234
    assert pg_watch.odoo_pid("psql") is None
    assert pg_watch.odoo_pid("") is None


def test_parse_sample_scrubs_sql_and_ignores_other_lines() -> None:
    line = _line("2026-12-16T00:00:00.000Z", [_session(9, "odoo-55", 3, "SELECT * FROM t WHERE q = 'shoes'")])

    sample = pg_watch.parse_sample(line)

    assert sample is not None
    assert sample["sessions"][0]["query"] == "SELECT * FROM t WHERE q = ?"
    assert sample["sessions"][0]["odoo_pid"] == 55
    assert pg_watch.parse_sample("WARNING: something\n") is None
    assert pg_watch.parse_sample('{"other": 1}') is None


def test_long_transactions_names_odoo_processes_past_the_threshold() -> None:
    sample = pg_watch.parse_sample(
        _line(
            "t",
            [_session(1, "odoo-10", 50), _session(2, "odoo-11", 5), _session(3, "odoo-10", 60)],
        )
    )
    assert sample is not None
    assert pg_watch.long_transactions(sample, 45) == [10]


def test_watch_command_is_a_bounded_loop_in_the_db_container() -> None:
    command = pg_watch.watch_command(Path("/repo"), "shopdb", 2, 300)

    assert command[:2] == ["docker", "compose"]
    assert "PGW_N=300" in command
    assert "PGW_DB=shopdb" in command
    assert any(part.startswith("PGW_SQL=") and "pg_blocking_pids" in part for part in command)
    assert command[-4:-1] == ["db", "sh", "-c"]
    assert '-lt "$PGW_N"' in command[-1]


def test_dump_command_sends_sigquit_to_the_given_processes() -> None:
    command = pg_watch.dump_command(Path("/repo"), [12, 34])
    assert command[-4:] == ["odoo", "sh", "-c", "kill -QUIT 12 34"]


def test_summarise_counts_waits_blockers_and_events() -> None:
    blocker = _session(1, "odoo-10", 70, "UPDATE stock_quant SET quantity = ?", state="idle in transaction")
    waiter = _session(
        2, "odoo-11", 30, "SELECT ... FOR UPDATE", wait_type="Lock", wait="transactionid", blocked_by=[1]
    )
    samples = [
        {"t": "a", "sessions": [blocker, waiter], "locks": [{"type": "transactionid", "mode": "ShareLock"}]},
        {"t": "b", "health": "failed"},
        {"t": "c", "dump": [10, 11]},
        {"t": "d", "sessions": [], "locks": []},
    ]

    summary = pg_watch.summarise(samples)

    assert (summary.samples, summary.first, summary.last) == (2, "a", "d")
    assert summary.max_active == 1  # the blocker is idle in its transaction
    assert summary.max_waiting == 1
    assert summary.health_failures == 1
    assert summary.dumps == ["c pids [10, 11]"]
    assert summary.lock_waits["transactionid ShareLock"] == 1
    assert summary.longest["xact_s"] == 70
    (text,) = summary.blockers
    assert "blocked by [idle in transaction] UPDATE stock_quant" in text
    rendered = pg_watch.render_summary(summary, 2)
    assert "Longest transaction: 70 s" in rendered
    assert "stack dumps: 1" in rendered


def _repo(tmp_path: Path) -> Path:
    (tmp_path / ".env").write_text("ODOO_DB_NAME=shopdb\n", encoding="utf-8")
    return tmp_path


class _Fakes:
    def __init__(self, lines: list[str], health: list[bool]) -> None:
        self.lines = lines
        self.health_answers = iter(health)
        self.commands: list[list[str]] = []
        self.ticks = 0.0
        self.start = datetime(2026, 12, 16, 1, 0, tzinfo=UTC)

    def open_lines(self, command: list[str]) -> Iterator[str]:
        self.commands.append(command)
        for line in self.lines:
            self.ticks += 20  # each sample is "20 s" later: past the health and dump intervals
            yield line

    def run(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    def environment(self) -> pg_watch.Environment:
        return pg_watch.Environment(
            open_lines=self.open_lines,
            run=self.run,
            health=lambda: next(self.health_answers, True),
            now=lambda: self.start + timedelta(seconds=self.ticks),
            clock=lambda: self.ticks,
        )


def test_watch_writes_samples_and_dumps_stacks_of_long_transactions(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    fakes = _Fakes(
        [
            "psql notice\n",
            _line("2026-12-16T01:00:20Z", [_session(1, "odoo-10", 5)]),
            _line("2026-12-16T01:00:40Z", [_session(1, "odoo-10", 50, "SELECT 'secret'")]),
        ],
        health=[True, True],
    )
    out = io.StringIO()

    assert pg_watch.watch(repo, 6, 2, 45, fakes.environment(), out) == 0

    (folder,) = (repo / "results").iterdir()
    assert folder.name == "pgwatch-20261216T010000Z"
    text = (folder / "samples.jsonl").read_text(encoding="utf-8")
    records = [json.loads(line) for line in text.splitlines()]
    assert [record.get("dump") for record in records] == [None, None, [10]]
    assert "secret" not in text
    assert fakes.commands[1][-1] == "kill -QUIT 10"
    assert "PGW_N=3" in fakes.commands[0]
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert meta["kind"] == "pgwatch"
    assert meta["config"] == {"seconds": 6, "interval_s": 2, "dump_after_s": 45}
    assert (folder / "summary.txt").read_text(encoding="utf-8") in out.getvalue()


def test_watch_dumps_every_odoo_session_when_the_shop_stops_answering(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sessions = [_session(1, "odoo-10", 2), _session(2, "odoo-11", 3)]
    fakes = _Fakes([_line(f"t{i}", sessions) for i in range(3)], health=[False, False, False])

    assert pg_watch.watch(repo, 6, 2, 45, fakes.environment(), io.StringIO()) == 0

    dumps = [command[-1] for command in fakes.commands[1:]]
    # From the second miss on; once a minute at most (the third sample is 20 s later).
    assert dumps == ["kill -QUIT 10 11"]


def test_watch_reports_a_stopped_loop(tmp_path: Path, capsys: Any) -> None:
    repo = _repo(tmp_path)

    def broken(command: list[str]) -> Iterator[str]:
        yield _line("t", [])
        raise pg_watch.WatchError("the psql loop in the db container stopped with exit code 2")

    env = pg_watch.Environment(open_lines=broken, health=lambda: True)
    assert pg_watch.watch(repo, 4, 2, 45, env, io.StringIO()) == 1
    assert "exit code 2" in capsys.readouterr().err
    (folder,) = (repo / "results").iterdir()
    assert "exit code 2" in json.loads((folder / "run.json").read_text(encoding="utf-8"))["note"]


def test_watch_refuses_without_a_database_name(tmp_path: Path, capsys: Any) -> None:
    (tmp_path / ".env").write_text("ODOO_DB_NAME=Bad Name\n", encoding="utf-8")
    assert pg_watch.watch(tmp_path, 4, env=pg_watch.Environment(), out=io.StringIO()) == 1
    assert "ODOO_DB_NAME" in capsys.readouterr().err
    assert not (tmp_path / "results").exists()
