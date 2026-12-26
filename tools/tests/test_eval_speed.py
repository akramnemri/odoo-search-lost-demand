"""The speed and outage table (protocol §7, E3 and E7), on made-up runs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from shoptools import request_log
from shoptools.eval import speed
from shoptools.events import EsResponse

START = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)
SHA = "a" * 40


def _iso(offset: float) -> str:
    return (START + timedelta(seconds=offset)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _write(repo: Path, run_id: str, profile: str, stream: str, ms: float, **changes: Any) -> None:
    folder = repo / "results" / run_id
    folder.mkdir(parents=True)
    rows = [",".join(request_log.COLUMNS)]
    for second in range(0, 730, 10):  # the warm-up is ten times slower and must not count
        took = ms * 10 if second < 120 else ms
        rows.append(f"{second},{_iso(second + took / 1000)},GET,{speed.SEARCH_ROW},{took},0")
    (folder / request_log.FILE_NAME).write_text("\n".join(rows) + "\n", encoding="utf-8")
    meta = {
        "config": {
            "profile": {"name": profile, "warmup_s": 120, "run_time_s": 600},
            "traffic_stream": stream,
        },
        "git_sha": SHA,
        "git_dirty": False,
        "shop_setup": {"odoo_workers": 4, "memory_limits_mb": {"odoo": 1536}},
        "machine": {"os": "Test", "cpu_count": 8, "ram_gb": 16},
    }
    (folder / "run.json").write_text(json.dumps(meta | changes), encoding="utf-8")


def _outage(**times: float) -> dict[str, Any]:
    return {"problem": "", "times": {name: _iso(offset) for name, offset in times.items()}}


class FakeEs:
    """One search event per 10 s; Odoo's fallback answers in [stop, closed)."""

    def __init__(self, stop: float = 0, closed: float = 0) -> None:
        self.stop, self.closed = stop, closed

    def __call__(self, method: str, path: str, body: Any = None) -> EsResponse:
        run_id = body["query"]["bool"]["filter"][0]["term"]["labels.run_id"]
        down = (self.stop, self.closed) if run_id == "broken" else (0, 0)
        hits = []
        for second in range(0, 730, 10):
            fallback = down[0] <= second < down[1]
            search = {"engine": speed.FALLBACK} if fallback else {"engine": "es_tuned_stock", "took_ms": 40}
            hits.append({"_source": {"@timestamp": _iso(second + 1), "search": search}})
        return EsResponse(200, {"timed_out": False, "_shards": {"failed": 0}, "hits": {"hits": hits}})


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for number, ms in ((1, 200.0), (2, 300.0), (3, 400.0)):
        _write(tmp_path, f"r{number}", "speed", f"traffic-{number}", ms)
    record = _outage(stop_requested=420, stopped=425, start_requested=540, answers_again=570)
    _write(tmp_path, "broken", "outage", "traffic-1", 200.0, outage=record)
    return tmp_path


def _run(repo: Path, runs: list[str], outage: str | None = None, git: str = SHA) -> int:
    return speed.run_speed(repo, runs, outage, FakeEs(420, 600), lambda _: git)


def test_mean_and_range_without_the_warm_up(repo: Path) -> None:
    assert _run(repo, ["r1", "r2", "r3"]) == 0
    text = (repo / speed.SUMMARY_FILE).read_text(encoding="utf-8")

    assert "| `r1` | traffic-1 | 60 | 200 | 200 | 200 | 200 | 40 | 0 of 60 | 0 of 60 |" in text
    assert "**300** (200–400)" in text and "**40** (40–40)" in text
    assert "Target met, clock error included, in every repetition" in text
    assert "outage" not in text.split("## Speed")[1]


def test_a_slow_repetition_misses_the_target(repo: Path) -> None:
    _write(repo, "slow", "speed", "traffic-4", 1200.0)

    assert _run(repo, ["r1", "slow"]) == 0
    text = (repo / speed.SUMMARY_FILE).read_text(encoding="utf-8")
    assert "Target missed, clock error included, in at least one repetition" in text


def test_outage_before_during_and_after(repo: Path) -> None:
    assert _run(repo, ["r1", "r2", "r3"], "broken") == 0
    text = (repo / speed.SUMMARY_FILE).read_text(encoding="utf-8")

    assert "stopped at minute 5.0" in text and "again at minute 7.0" in text
    assert "It answered again 150 s after the stop" in text
    assert "| Before | 300 | 30 | 200 | 200 | 0 of 30 | es_tuned_stock 30 |" in text
    assert "| 150 | 15 | 200 | 200 | 0 of 15 | odoo_fallback 15 |" in text
    assert "| After | 150 | 15 | 200 | 200 | 0 of 15 | es_tuned_stock 12, odoo_fallback 3 |" in text
    assert "came 21.0 s after Elasticsearch answered again" in text


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"git_dirty": True}, "changed working copy"),
        ({"outage": None}, "no complete outage"),
        ({"outage": {"problem": "did not answer", "times": {}}}, "did not answer"),
        (
            {"outage": _outage(stop_requested=420, start_requested=540, answers_again=725)},
            "not inside the measured time",
        ),
    ],
)
def test_an_unusable_outage_run_is_refused(repo: Path, changes: Any, message: str, capsys) -> None:
    _write(repo, "other", "outage", "traffic-1", 200.0, **changes)

    assert _run(repo, ["r1"], "other") == 1
    assert message in capsys.readouterr().err
    assert not (repo / speed.SUMMARY_FILE).exists()


def test_refused_runs(repo: Path, capsys) -> None:
    _write(repo, "again", "speed", "traffic-1", 200.0)

    assert _run(repo, ["r1", "again"]) == 1
    assert "same traffic" in capsys.readouterr().err
    assert _run(repo, ["broken"]) == 1
    assert "profile 'outage'" in capsys.readouterr().err
    assert _run(repo, ["r9"]) == 1
    assert "no readable run" in capsys.readouterr().err


def test_nothing_is_written_from_a_changed_folder(repo: Path) -> None:
    assert _run(repo, ["r1"], git=SHA + "-dirty") == 0
    assert not (repo / speed.SUMMARY_FILE).exists()


def test_a_slow_clock_is_corrected() -> None:
    """The shoppers' clock counts 100 s while 105 s pass, with one step back of the wall clock."""
    walls = [START.timestamp() + 1.05 * second for second in range(101)]
    clock = speed.Clock(walls, [float(second) for second in range(101)])

    assert clock.slowness == pytest.approx(1.05)
    assert clock.offset(START + timedelta(seconds=52.5)) == pytest.approx(50)
    assert clock.offset(START - timedelta(seconds=3)) == pytest.approx(-3)
    assert clock.offset(START + timedelta(seconds=107)) == pytest.approx(102)


def test_the_clock_error_can_miss_the_target(repo: Path) -> None:
    folder = repo / "results" / "drift"
    _write(repo, "drift", "speed", "traffic-5", 960.0)
    rows = [",".join(request_log.COLUMNS)]
    for second in range(0, 730, 10):
        rows.append(f"{second},{_iso((second + 0.96) * 1.05)},GET,{speed.SEARCH_ROW},960,0")
    (folder / request_log.FILE_NAME).write_text("\n".join(rows) + "\n", encoding="utf-8")

    assert _run(repo, ["drift"]) == 0
    text = (repo / speed.SUMMARY_FILE).read_text(encoding="utf-8")
    assert "ran 5.0% to 5.0% slower" in text and "**1,008 ms**" in text
    assert "Target missed" in text
