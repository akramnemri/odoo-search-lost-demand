"""REES46 replay engine (Task 7.3) on the synthetic REES46 fixture of Task 7.2: pacing math, per-event
outcomes, checkpoint, stop and resume. A fake clock and a fake Elasticsearch: no waiting, no network.

`tools/tests/test_events_es.py` replays the same fixture into a throwaway stream (`uv run shop test events`).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_data_rees46 import repo as repo  # noqa: F401 (fixture)
from test_data_rees46_reader import ROWS, archive_of, read
from test_data_rees46_reader import fetched as fetched  # noqa: F401 (fixture)
from test_data_rees46_reader import wide_size_check as wide_size_check  # noqa: F401 (fixture)

from shoptools import cli, events, replay
from shoptools.data import rees46_reader
from shoptools.replay import Checkpoint, Engine, RateLimit, ReplayError, Request, Schedule, StopFlag

START = 1_800_000_000.0  # the fake wall clock at the start (2027-01-15)
FROM = "2019-10-01T00:00:00+00:00"
TO = "2019-10-04T00:00:00+00:00"


class FakeTime:
    def __init__(self) -> None:
        self.now = START

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.now += seconds


class FakeStream:
    """Stores by `event.id` like `op_type: create`: a second copy answers 409. `script` answers instead,
    per request, a list of statuses (or an exception to raise)."""

    def __init__(self, time: FakeTime, script: list[Any] | None = None) -> None:
        self.time = time
        self.docs: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[float, list[str]]] = []
        self.script = list(script or [])
        self.on_send: Any = None

    def __call__(self, batch: Sequence[events.Event]) -> list[dict[str, Any]]:
        if self.on_send:
            self.on_send(len(self.requests))
        planned = self.script.pop(0) if self.script else None
        if isinstance(planned, Exception):
            raise planned
        self.requests.append((self.time.now, [event["event"]["id"] for event in batch]))
        answers = []
        for index, event in enumerate(batch):
            status = planned[index] if planned else None
            if status is None:
                status = 409 if event["event"]["id"] in self.docs else 201
            if status == 201:
                self.docs[event["event"]["id"]] = json.loads(json.dumps(event))
            answer: dict[str, Any] = {"status": status}
            if status == 400:
                answer["error"] = {
                    "type": "document_parsing_exception",
                    "reason": "wrapped",
                    "caused_by": {
                        "type": "illegal_argument_exception",
                        "reason": "event refused: unknown source",
                    },
                }
            answers.append(answer)
        return answers


def checkpoint(**options: Any) -> Checkpoint:
    values = {
        "run_id": "replay-test",
        "start": FROM,
        "end": TO,
        "speed": 3600.0,
        "max_rate": None,
        "batch": 2000,
    }
    values.update(options)
    return Checkpoint(**values)


def engine(
    time: FakeTime, stream: FakeStream, point: Checkpoint, **options: Any
) -> tuple[Engine, list, list]:
    saved: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    built = Engine(
        send=stream,
        checkpoint=point,
        save=lambda cp, now: saved.append({"row": cp.row, "at": now, "sent": cp.counts.sent}),
        refused=refused.append,
        write=lambda text: None,
        stop=options.pop("stop", StopFlag()),
        clock=time.clock,
        sleep=time.sleep,
        **options,
    )
    return built, saved, refused


def rows(tmp_path: Path, **options: Any) -> list[tuple[str, rees46_reader.ReplayRow]]:
    return [
        ("2019-Oct.csv", item) for item in read(archive_of(tmp_path, ROWS), run_id="replay-test", **options)
    ]


def stamp_seconds(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


# --- pacing math -----------------------------------------------------------------------------------------


def test_due_time_is_the_shifted_event_time_divided_by_speed() -> None:
    origin = datetime(2019, 10, 1, tzinfo=UTC)
    schedule = Schedule(origin, anchor=START, speed=60)

    assert schedule.due(origin) == START
    assert schedule.due(origin + timedelta(hours=1)) == START + 60  # one hour of 2019 in one minute
    assert Schedule(origin, START, 0.5).due(origin + timedelta(seconds=10)) == START + 20  # slower than live


def test_stamp_is_iso_utc_with_milliseconds() -> None:
    assert replay.stamp(START + 0.25) == "2027-01-15T08:00:00.250Z"


def test_rate_limit_spreads_requests() -> None:
    limit = RateLimit(100.0)
    assert limit.wait_before(START) == 0  # the first request leaves at once
    limit.sent(50, START)
    assert limit.wait_before(START) == pytest.approx(0.5)
    assert limit.wait_before(START + 0.2) == pytest.approx(0.3)
    limit.sent(50, START + 0.5)
    assert limit.free_at == pytest.approx(START + 1.0)
    assert RateLimit(None).wait_before(START) == 0


def test_events_are_stamped_and_sent_at_their_due_time(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    run, _, _ = engine(time, stream, checkpoint(speed=3600.0))  # one day of 2019 in 24 s

    assert run.run(rows(tmp_path)) is True

    origin = datetime.fromisoformat(FROM)
    stored = {doc["event"]["id"]: doc for doc in stream.docs.values()}
    for _, item in rows(tmp_path):
        expected = START + (item.event_time - origin).total_seconds() / 3600
        assert stamp_seconds(stored[item.event["event"]["id"]]["@timestamp"]) == pytest.approx(
            expected, abs=1e-3
        )
    # Never sent before due, and never more than FLUSH_SECONDS (+ one wait slice) after.
    for sent_at, ids in stream.requests:
        dues = [stamp_seconds(stored[event_id]["@timestamp"]) for event_id in ids]
        assert sent_at >= max(dues) - 1e-6
        assert sent_at - min(dues) <= replay.FLUSH_SECONDS + replay.WAIT_SLICE_SECONDS + 1e-6
    # The last row (2019-10-03 08:00) is due 56 h / 3600 = 56 s after the start.
    assert time.now == pytest.approx(START + 56, abs=1)


def test_events_due_together_share_one_request(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    run, _, _ = engine(time, stream, checkpoint(speed=10**9))  # the whole range due at once

    run.run(rows(tmp_path))

    assert len(stream.requests) == 1
    assert len(stream.requests[0][1]) == 6  # the wishlist row is not an event


def test_batch_size_caps_a_request(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    run, saved, _ = engine(time, stream, checkpoint(speed=10**9, batch=4))

    run.run(rows(tmp_path))

    assert [len(ids) for _, ids in stream.requests] == [4, 2]
    assert [entry["row"] for entry in saved] == [4, 7]  # a checkpoint after each answered request


def test_a_replay_behind_schedule_still_sends_full_requests(tmp_path: Path) -> None:
    """Task 7.4 run: once every event was overdue, each one left alone (45 events/s, the lag growing)."""
    time = FakeTime()
    stream = FakeStream(time)

    def slow(batch: Sequence[events.Event]) -> list[dict[str, Any]]:
        time.sleep(2.0)  # Elasticsearch takes 2 s per request: the replay falls behind
        return FakeStream.__call__(stream, batch)

    run, _, _ = engine(time, stream, checkpoint(speed=10**9, batch=3))
    run.send = slow

    run.run(rows(tmp_path))

    assert [len(ids) for _, ids in stream.requests] == [3, 3]


def test_max_rate_caps_events_per_second(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    run, _, _ = engine(time, stream, checkpoint(speed=10**9, batch=1, max_rate=2.0))

    run.run(rows(tmp_path))

    times = [sent_at for sent_at, _ in stream.requests]
    assert [round(later - earlier, 6) for earlier, later in zip(times, times[1:], strict=False)] == [0.5] * 5


def test_lag_is_measured_when_the_rate_cap_holds_events_back(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    run, _, _ = engine(time, stream, checkpoint(speed=10**9, batch=1, max_rate=1.0))

    run.run(rows(tmp_path))

    assert run.lag == pytest.approx(5.0, abs=0.01)  # the 6th event, due at once, left 5 s later


# --- per-event outcomes ----------------------------------------------------------------------------------


def test_outcomes_are_counted_and_refusals_written_without_values(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time, script=[[201, 409, 400, 201, 201, 201]])
    run, _, refused = engine(time, stream, checkpoint(speed=10**9))

    run.run(rows(tmp_path))

    counts = run.checkpoint.counts
    assert (counts.sent, counts.stored, counts.duplicates, counts.refused) == (6, 4, 1, 1)
    assert refused == [
        {
            "row": 3,
            "event_id": rees46_reader.event_id("2019-Oct.csv", 3),
            "status": 400,
            "type": "illegal_argument_exception",
            "reason": "event refused: unknown source",
        }
    ]


def test_events_answered_429_or_5xx_are_sent_again(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time, script=[[201, 429, 201, 503, 201, 201]])
    run, _, _ = engine(time, stream, checkpoint(speed=10**9))

    run.run(rows(tmp_path))

    assert [len(ids) for _, ids in stream.requests] == [6, 2]
    assert run.checkpoint.counts.stored == 6
    assert run.checkpoint.counts.retried == 2
    assert len(stream.docs) == 6


def test_a_request_without_answer_is_sent_again(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time, script=[events.EventsError("no answer"), events.EventsError("no answer")])
    run, _, _ = engine(time, stream, checkpoint(speed=10**9))

    run.run(rows(tmp_path))

    assert len(stream.docs) == 6
    assert time.now == pytest.approx(START + 1 + 2)  # backoff 1 s, then 2 s


def test_the_replay_stops_after_the_retries_and_keeps_the_last_checkpoint(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time, script=[None] + [events.EventsError("no answer")] * (replay.RETRIES + 1))
    run, saved, _ = engine(time, stream, checkpoint(speed=10**9, batch=4))

    with pytest.raises(ReplayError, match="after 3 retries"):
        run.run(rows(tmp_path))

    assert [entry["row"] for entry in saved] == [4]  # the second request never got an answer


# --- stop and resume -------------------------------------------------------------------------------------


def test_a_stop_sends_the_due_events_and_resume_stores_each_row_once(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    flag = StopFlag()
    stream.on_send = lambda number: flag.request() if number == 1 else None  # Ctrl+C during the 2nd request
    first, saved, _ = engine(time, stream, checkpoint(batch=1), stop=flag)

    assert first.run(rows(tmp_path)) is False
    stopped_at = first.checkpoint.row
    assert stopped_at == saved[-1]["row"] == 2  # the request in flight finished and was recorded
    assert len(stream.docs) == 2

    # Resume: after the checkpoint's row, from the checkpoint's event time, "now" as the new anchor.
    time.sleep(3600)  # an hour later
    resumed_at = time.now
    origin = datetime.fromisoformat(first.checkpoint.event_time)
    second, _, _ = engine(time, stream, first.checkpoint, origin=origin)
    assert second.run(rows(tmp_path, start_row=stopped_at)) is True

    assert len(stream.docs) == 6
    assert second.checkpoint.counts.duplicates == 0
    assert second.checkpoint.counts.stored == 6
    sent = [event_id for _, ids in stream.requests for event_id in ids]
    assert len(sent) == len(set(sent)) == 6
    # The timeline goes on from the resume (decision A1): from the checkpoint's row (2019-10-01 00:00:00),
    # row 3 (23:59:59) is 86,399 s of 2019 later, so due 86,399 / 3600 s after the resume.
    row_3 = stream.docs[rees46_reader.event_id("2019-Oct.csv", 3)]
    assert stamp_seconds(row_3["@timestamp"]) == pytest.approx(resumed_at + 86399 / 3600, abs=1e-3)


def test_resume_after_a_crash_counts_rows_already_stored_as_duplicates(tmp_path: Path) -> None:
    """A crash between an answer and its checkpoint: the resume sends those rows again; 409, never twice."""
    time = FakeTime()
    stream = FakeStream(time)
    first, _, _ = engine(time, stream, checkpoint(speed=10**9, batch=2))
    first.run(rows(tmp_path)[:4])  # 4 rows stored; pretend the checkpoint stayed at row 2
    point = checkpoint(
        speed=10**9, batch=2, file="2019-Oct.csv", row=2, event_time="2019-10-01T00:00:00+00:00"
    )

    second, _, _ = engine(time, stream, point)
    second.run(rows(tmp_path, start_row=2))

    assert (point.counts.duplicates, point.counts.stored) == (2, 2)
    assert len(stream.docs) == 6


def test_a_second_ctrl_c_stops_at_once() -> None:
    flag = StopFlag()
    flag.request()
    with pytest.raises(KeyboardInterrupt):
        flag.request()


# --- the command -----------------------------------------------------------------------------------------


def run_command(root: Path, time: FakeTime, stream: FakeStream, out: list[str], **options: Any) -> int:
    request = Request(
        **{
            "start": None,
            "end": None,
            "speed": None,
            "max_rate": None,
            "batch": None,
            "resume": None,
            **options,
        }
    )
    return replay.run_replay(root, request, write=out.append, send=stream, clock=time.clock, sleep=time.sleep)


def run_folders(root: Path) -> list[Path]:
    return sorted((root / "results").glob("replay-*"))


def test_command_replays_records_and_refuses_to_resume_a_finished_run(fetched: Path) -> None:  # noqa: F811
    time = FakeTime()
    stream = FakeStream(time, script=[[201, 201, 400, 201, 201, 201]])
    out: list[str] = []

    code = run_command(fetched, time, stream, out, start="2019-10-01", end="2019-10-03", speed=10**6)

    assert code == 0, out
    [folder] = run_folders(fetched)
    point = json.loads((folder / "checkpoint.json").read_text(encoding="utf-8"))
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert point["finished"] is True and point["row"] == 7
    assert meta["kind"] == "replay" and meta["finished"] is True
    assert meta["counts"]["stored"] == 5 and meta["counts"]["refused"] == 1
    assert meta["command"].startswith("uv run shop replay --from 2019-10-01T00:00:00+00:00")
    assert meta["sessions"][0]["unknown_types"] == {"wishlist": 1}
    assert len((folder / "refused.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    assert {doc["labels"]["run_id"] for doc in stream.docs.values()} == {folder.name}
    assert all(doc["source"] == "rees46" and doc["traffic"] == "replay" for doc in stream.docs.values())

    assert run_command(fetched, time, stream, out, resume=folder.name) == 1
    assert "is finished" in out[-1]


def test_command_stops_on_ctrl_c_and_resumes_the_latest_run(
    fetched: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    flag = StopFlag()
    stream.on_send = lambda number: flag.request() if number == 2 else None
    out: list[str] = []
    monkeypatch.setattr(replay, "StopFlag", lambda: flag)

    assert (
        run_command(fetched, time, stream, out, start="2019-10-01", end="2019-10-03", speed=60.0, batch=1)
        == 130
    )
    [folder] = run_folders(fetched)
    assert "Resume with: uv run shop replay --resume " + folder.name in out[-1]
    point = json.loads((folder / "checkpoint.json").read_text(encoding="utf-8"))
    assert (point["finished"], point["stopped"], point["row"]) == (False, "ctrl-c", 3)

    monkeypatch.setattr(replay, "StopFlag", StopFlag)
    stream.on_send = None
    time.sleep(1)  # another second, so a new run would get another folder
    assert run_command(fetched, time, stream, out, resume="", speed=60.0, max_rate=1000.0) == 0
    assert run_folders(fetched) == [folder]
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert [session["counts"]["stored"] for session in meta["sessions"]] == [3, 3]
    assert meta["sessions"][1]["rows_skipped"] == 3
    assert meta["sessions"][1]["command"] == f"uv run shop replay --resume {folder.name}"
    assert (
        len(stream.docs) == 6 and json.loads((folder / "checkpoint.json").read_text())["max_rate"] == 1000.0
    )


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"start": "2019-10-01", "end": "2019-10-02"}, "needs --from, --to and --speed"),
        ({"start": "2019-10-02", "end": "2019-10-01", "speed": 60.0}, "not after --from"),
        ({"start": "2019-10-01", "end": "2019-10-02", "speed": 0.0}, "--speed must be greater than 0"),
        ({"start": "2019-10-01", "end": "2019-10-02", "speed": 1.0, "max_rate": -1.0}, "--max-rate"),
        ({"start": "2019-10-01", "end": "2019-10-02", "speed": 1.0, "batch": 0}, "--batch"),
        ({"start": "2019-13-01", "end": "2019-10-02", "speed": 1.0}, "not a date"),
        ({"start": "2018-01-01", "end": "2018-01-02", "speed": 1.0}, "no REES46 file covers"),
        ({"start": "2019-11-01", "end": "2019-11-02", "speed": 1.0}, "not fetched and recorded"),
        ({"resume": ""}, "no unfinished replay run"),
        ({"resume": "replay-nope"}, "no checkpoint for run"),
    ],
)
def test_command_refuses_bad_requests(fetched: Path, options: dict[str, Any], message: str) -> None:  # noqa: F811
    out: list[str] = []
    assert run_command(fetched, FakeTime(), FakeStream(FakeTime()), out, **options) == 1
    assert message in out[-1]
    assert not run_folders(fetched)


def test_resume_refuses_changed_range_or_speed(fetched: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    time = FakeTime()
    stream = FakeStream(time)
    flag = StopFlag()
    stream.on_send = lambda number: flag.request()
    monkeypatch.setattr(replay, "StopFlag", lambda: flag)
    out: list[str] = []
    assert (
        run_command(fetched, time, stream, out, start="2019-10-01", end="2019-10-03", speed=60.0, batch=1)
        == 130
    )

    assert run_command(fetched, time, stream, out, resume="", speed=120.0, end="2019-10-04") == 1
    assert "--to, --speed differ from run" in out[-1]


def test_cli_passes_the_options(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Request] = []
    monkeypatch.setattr(replay, "run_replay", lambda root, request: seen.append(request) or 0)

    assert (
        cli.main(
            ["replay", "--from", "2019-10-01", "--to", "2019-10-07", "--speed", "60", "--max-rate", "5000"]
        )
        == 0
    )
    assert cli.main(["replay", "--resume"]) == 0
    assert cli.main(["replay", "--resume", "replay-20270115T080000Z", "--batch", "500"]) == 0

    assert seen[0] == Request("2019-10-01", "2019-10-07", 60.0, 5000.0, None, None)
    assert seen[1].resume == ""
    assert (seen[2].resume, seen[2].batch) == ("replay-20270115T080000Z", 500)


# --- resources and disk guard (Task 7.4) -----------------------------------------------------------------


def test_the_watch_samples_at_start_every_30_s_and_at_the_end(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    seen: list[tuple[float, int]] = []
    run, _, _ = engine(time, stream, checkpoint(speed=3600.0), watch=lambda now, n: seen.append((now, n)))

    run.run(rows(tmp_path))  # 56 s of wall time

    offsets = [round(now - START) for now, _ in seen]
    assert offsets[0] == 0 and offsets[-1] == 56
    assert all(later - earlier >= 30 for earlier, later in zip(offsets[:-2], offsets[1:-1], strict=False))
    assert seen[0][1] == 0 and seen[-1][1] == 6


def test_the_disk_guard_stops_the_replay_cleanly(tmp_path: Path) -> None:
    time = FakeTime()
    stream = FakeStream(time)
    free = iter([50e9, 19e9])
    watch = replay.ResourceWatch(
        figures=lambda: {"heap_percent": 40, "heap_used_bytes": 1, "node_docs": 1, "store_bytes": 1},
        disk_free=lambda: int(next(free, 19e9)),
        minimum_free_bytes=20e9,
        record=lambda sample: None,
    )
    run, saved, _ = engine(time, stream, checkpoint(speed=3600.0), watch=watch)

    assert run.run(rows(tmp_path)) is False
    assert run.stop_reason == "free disk 19.0 GB is below the doctor's minimum 20 GB"
    assert saved and saved[-1]["row"] == run.checkpoint.row  # what was due was sent and recorded
    assert len(stream.docs) < 6


def test_a_resource_sample_survives_an_elasticsearch_error() -> None:
    samples: list[dict[str, Any]] = []

    def figures() -> dict[str, int]:
        raise events.EventsError("no answer")

    watch = replay.ResourceWatch(figures, lambda: int(30e9), 20e9, samples.append)
    assert watch(START, 12) is None
    assert samples == [
        {"at": replay.stamp(START), "answered": 12, "error": "no answer", "disk_free_bytes": int(30e9)}
    ]


def test_node_figures_add_up_the_nodes() -> None:
    def node(percent: int, heap: int, docs: int, store: int) -> dict[str, Any]:
        return {
            "jvm": {"mem": {"heap_used_percent": percent, "heap_used_in_bytes": heap}},
            "indices": {"docs": {"count": docs}, "store": {"size_in_bytes": store}},
        }

    body = {"nodes": {"a": node(40, 100, 10, 1000), "b": node(55, 200, 5, 500)}}
    asked: list[str] = []

    def call(method: str, path: str, body_: Any = None) -> events.EsResponse:
        asked.append(path)
        return events.EsResponse(200, body)

    assert replay.node_figures(call) == {
        "heap_percent": 55,
        "heap_used_bytes": 300,
        "node_docs": 15,
        "store_bytes": 1500,
    }
    assert asked[0].startswith("/_nodes/stats/jvm,indices?filter_path=")
    with pytest.raises(events.EventsError, match="HTTP 403"):
        replay.node_figures(lambda *args: events.EsResponse(403, {}))


def test_command_stops_on_low_disk_with_exit_1_and_a_resumable_checkpoint(fetched: Path) -> None:  # noqa: F811
    time = FakeTime()
    stream = FakeStream(time)
    out: list[str] = []
    request = Request("2019-10-01", "2019-10-03", 60.0, None, 1, None)
    calls = iter([None, "free disk 19.0 GB is below the doctor's minimum 20 GB"])

    code = replay.run_replay(
        fetched,
        request,
        write=out.append,
        send=stream,
        clock=time.clock,
        sleep=time.sleep,
        watch=lambda now, n: next(calls, None),
    )

    assert code == 1
    [folder] = run_folders(fetched)
    point = json.loads((folder / "checkpoint.json").read_text(encoding="utf-8"))
    assert point["finished"] is False and point["stopped"].startswith("free disk 19.0 GB")
    assert any("free some space, then resume" in line for line in out)


# --- summary (Task 7.4) ----------------------------------------------------------------------------------

META = {
    "run_id": "replay-20270115T080000Z",
    "command": "uv run shop replay --from 2019-10-01T00:00:00+00:00 --to 2019-10-09T00:00:00+00:00 --speed 2",
    "git": "abc123",
    "range": {"from": "2019-10-01T00:00:00+00:00", "to": "2019-10-09T00:00:00+00:00"},
    "speed": 200.0,
    "max_rate": 8000.0,
    "batch": 2000,
    "machine": "Windows AMD64, Python 3.12",
    "finished": True,
    "counts": {"sent": 12_000, "stored": 11_990, "duplicates": 5, "refused": 5, "retried": 0},
    "sessions": [
        {"started_at": "2027-01-15T08:00:00.000Z", "git": "abc1234def"},
        {"started_at": "2027-01-15T09:00:00.000Z", "git": "fed4321abc", "seconds": 60.0, "stopped": None},
    ],
}


def sample(seconds: float, answered: int, **figures: Any) -> dict[str, Any]:
    return {"at": replay.stamp(START + seconds), "answered": answered, **figures}


def test_volume_figures_from_the_samples() -> None:
    samples = [
        sample(
            0, 0, heap_percent=30, heap_used_bytes=600, node_docs=1000, store_bytes=10_000, disk_free_bytes=30
        ),
        sample(
            30,
            3000,
            heap_percent=70,
            heap_used_bytes=1400,
            node_docs=4000,
            store_bytes=310_000,
            disk_free_bytes=28,
        ),
        sample(60, 12_000, error="no answer", disk_free_bytes=27),
        sample(
            90,
            12_000,
            heap_percent=50,
            heap_used_bytes=1000,
            node_docs=13_000,
            store_bytes=1_210_000,
            disk_free_bytes=29,
        ),
    ]

    figures = replay.volume_figures(META, samples)

    assert figures["mean_rate"] == pytest.approx(12_000 / 90)  # from the samples, not the sessions
    assert figures["seconds"] == 90.0
    assert figures["peak_rate"] == 300.0  # 9,000 between 30 s and 60 s
    assert figures["store_growth_bytes"] == 1_200_000
    assert figures["bytes_per_event"] == pytest.approx(1_200_000 / 12_000)
    assert (figures["heap_percent_max"], figures["heap_used_bytes_max"]) == (70, 1400)
    assert (figures["disk_free_first"], figures["disk_free_min"], figures["disk_free_last"]) == (30, 27, 29)
    paused = [sample(0, 0), sample(30, 100), sample(3600, 100), sample(3630, 400)]  # a pause between sessions
    assert replay.volume_figures(META, paused)["mean_rate"] == pytest.approx(400 / 60)
    empty = replay.volume_figures({**META, "sessions": []}, [])
    assert empty["mean_rate"] is None and empty["bytes_per_event"] is None


def test_summary_is_written_from_the_run_folder(tmp_path: Path) -> None:
    folder = tmp_path / "results" / META["run_id"]
    replay.write_json(folder / "run.json", META)
    (folder / "resources.jsonl").write_text(
        "\n".join(
            json.dumps(item)
            for item in [
                sample(
                    0,
                    0,
                    heap_percent=30,
                    heap_used_bytes=6e8,
                    node_docs=10,
                    store_bytes=1e9,
                    disk_free_bytes=3e10,
                ),
                sample(
                    30,
                    9000,
                    heap_percent=40,
                    heap_used_bytes=8e8,
                    node_docs=9010,
                    store_bytes=2e9,
                    disk_free_bytes=2.9e10,
                ),
            ]
        ),
        encoding="utf-8",
    )
    queries: list[dict[str, Any]] = []
    counts = {"labels.run_id": 11_990, "source": 10_201_396}
    out: list[str] = []

    def count(query: dict[str, Any]) -> int:
        queries.append(query)
        return counts[next(iter(query["term"]))]

    assert replay.run_summary(tmp_path, None, write=out.append, count=count, now=lambda: START) == 0

    text = (tmp_path / "results" / "summary" / "rees46-volume.md").read_text(encoding="utf-8")
    assert queries == [{"term": {"labels.run_id": META["run_id"]}}, {"term": {"source": "rees46"}}]
    assert f"`uv run shop replay summary {META['run_id']}`" in text
    assert "| All `source: rees46` events in the stream | 10,201,396 |" in text
    assert "| Target ≥ 10,000,000 `rees46` events (04 §11.5) | met |" in text
    assert (
        "| Sessions (start, resumes) | 2: 2027-01-15 08:00 (git abc1234), no record (the process was stopped "
        "from outside); 2027-01-15 09:00 (git fed4321), 60 s |"
    ) in text
    assert "| Max rate (start / last session) | 8000.0 / none |" in text
    assert "| Bytes per event (store growth / document growth) | 111,111 B |" in text
    assert "| Peak rate (between two samples) | 300 events/s |" in text
    assert "10,201,396 rees46 events" in out[-1]


def test_summary_refuses_without_a_run(tmp_path: Path) -> None:
    out: list[str] = []
    assert replay.run_summary(tmp_path, None, write=out.append, count=lambda q: 0) == 1
    assert "no replay run yet" in out[-1]
    assert replay.run_summary(tmp_path, "replay-nope", write=out.append, count=lambda q: 0) == 1
    assert "no run record" in out[-1]


def test_cli_summary_and_a_stray_run_id(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []
    monkeypatch.setattr(replay, "run_summary", lambda root, run: seen.append(run) or 0)

    assert cli.main(["replay", "summary"]) == 0
    assert cli.main(["replay", "summary", "replay-20270115T080000Z"]) == 0
    assert seen == [None, "replay-20270115T080000Z"]
    with pytest.raises(SystemExit) as exit_info:  # a run ID goes with `summary` or `--resume RUN_ID`
        cli.main(["replay", "--from", "2019-10-01", "replay-x"])
    assert exit_info.value.code == 2
