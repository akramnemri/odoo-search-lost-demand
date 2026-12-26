"""The planned Elasticsearch outage of a shopper run (protocol §7, E7)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from shoptools import outage

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)


class Fake:
    def __init__(self, stop_fails: bool = False, answers_after: int = 1) -> None:
        self.calls: list[str] = []
        self.stop_fails, self.answers_after = stop_fails, answers_after

    def control(self) -> outage.Control:
        return outage.Control(self.stop, self.start, self.answers, lambda: -2.0, lambda: NOW)

    def stop(self) -> None:
        self.calls.append("stop")
        if self.stop_fails:
            raise outage.OutageError("stop failed")

    def start(self) -> None:
        self.calls.append("start")

    def answers(self) -> bool:
        self.calls.append("ask")
        return self.calls.count("ask") >= self.answers_after


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(outage, "POLL_S", 0.001)


def test_stops_then_starts_and_records_the_container_clock() -> None:
    fake = Fake(answers_after=3)
    planned = outage.Outage(fake.control(), 0, 0)
    planned.begin()
    time.sleep(0.1)
    record = planned.close()

    assert fake.calls == ["stop", "start", "ask", "ask", "ask"]
    assert record.problem == ""
    assert list(record.times) == ["stop_requested", "stopped", "start_requested", "answers_again"]
    assert record.times["stopped"] == (NOW - timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def test_a_run_that_ends_early_never_leaves_elasticsearch_stopped() -> None:
    fake = Fake()
    planned = outage.Outage(fake.control(), 0, 600)
    planned.begin()
    while "stop" not in fake.calls:
        time.sleep(0.001)
    planned.close()

    assert fake.calls == ["stop", "start", "ask"]


def test_a_failed_stop_still_starts_and_is_reported() -> None:
    fake = Fake(stop_fails=True)
    planned = outage.Outage(fake.control(), 0, 0)
    planned.begin()

    assert planned.close().problem == "stop failed"
    assert "start" in fake.calls


def test_a_run_shorter_than_the_plan_has_no_outage() -> None:
    fake = Fake()
    planned = outage.Outage(fake.control(), 600, 700)
    planned.begin()

    assert planned.close().problem == "the run ended before the outage"
    assert fake.calls == []


def test_elasticsearch_that_stays_down_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(outage, "ANSWER_TIMEOUT_S", 0.01)
    planned = outage.Outage(Fake(answers_after=10**9).control(), 0, 0)
    planned.begin()

    assert "did not answer" in planned.close().problem
