"""A planned Elasticsearch outage during a shopper run (Task 8.5, protocol §7, E7).

`shop shoppers run --profile outage` stops the Elasticsearch container at a fixed time of the run and starts
it again later, from a thread beside Locust. Whatever happens, `close` starts it again before the run ends.
The times are written on the clock of the Docker containers, like the shop's events and the request log.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shoptools import events, stack

ANSWER_TIMEOUT_S = 240
POLL_S = 0.5


class OutageError(Exception):
    pass


@dataclass
class Control:
    """The real commands; tests replace them."""

    stop: Callable[[], None]
    start: Callable[[], None]
    answers: Callable[[], bool]
    clock_ahead_s: Callable[[], float]  # container clock minus this computer's clock
    now: Callable[[], datetime] = lambda: datetime.now(UTC)


@dataclass
class Record:
    from_s: int
    to_s: int
    clock_ahead_s: float = 0.0
    times: dict[str, str] = field(default_factory=dict)
    problem: str = ""


def docker_control(repo_root: Path) -> Control:
    def compose(*args: str) -> str:
        done = subprocess.run(
            stack.compose_command(repo_root, *args), capture_output=True, text=True, timeout=120, check=False
        )
        if done.returncode != 0:
            raise OutageError(f"docker compose {' '.join(args)}: {done.stderr.strip()[-300:]}")
        return done.stdout

    def clock_ahead_s() -> float:
        before = time.time()
        container = float(compose("exec", "-T", "odoo", "date", "+%s.%N"))
        return container - (before + time.time()) / 2

    def answers() -> bool:
        try:
            call = events.es_caller("shop_tools", events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"))
            return call("GET", "/shop-products/_count").status == 200
        except events.EventsError:
            return False

    return Control(
        stop=lambda: _drop(compose("stop", "elasticsearch")),
        start=lambda: _drop(compose("start", "elasticsearch")),
        answers=answers,
        clock_ahead_s=clock_ahead_s,
    )


def _drop(_: object) -> None:
    """Drops a command's output."""


class Outage:
    def __init__(self, control: Control, from_s: int, to_s: int) -> None:
        self.record = Record(from_s, to_s, round(control.clock_ahead_s(), 3))
        self._control = control
        self._cancelled = threading.Event()
        self._thread = threading.Thread(target=self._run, name="outage", daemon=True)
        self._down = False

    def begin(self) -> None:
        self._thread.start()

    def _mark(self, name: str) -> None:
        moment = self._control.now() + timedelta(seconds=self.record.clock_ahead_s)
        self.record.times[name] = moment.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def _run(self) -> None:
        begun = time.monotonic()
        try:
            if self._cancelled.wait(self.record.from_s):
                return
            self._mark("stop_requested")
            self._down = True
            self._control.stop()
            self._mark("stopped")
            self._cancelled.wait(max(0.0, self.record.to_s - (time.monotonic() - begun)))
        except (OutageError, OSError, subprocess.SubprocessError) as error:
            self.record.problem = str(error)
        finally:
            self._bring_back()

    def _bring_back(self) -> None:
        if not self._down:
            return
        try:
            self._mark("start_requested")
            self._control.start()
            deadline = time.monotonic() + ANSWER_TIMEOUT_S
            while not self._control.answers():
                if time.monotonic() > deadline:
                    raise OutageError(f"Elasticsearch did not answer within {ANSWER_TIMEOUT_S} s")
                time.sleep(POLL_S)
            self._mark("answers_again")
            self._down = False
        except (OutageError, OSError, subprocess.SubprocessError) as error:
            self.record.problem = str(error)

    def close(self) -> Record:
        """Ends the outage if it is still running, and gives its times."""
        self._cancelled.set()
        self._thread.join()
        if "answers_again" not in self.record.times and not self.record.problem:
            self.record.problem = "the run ended before the outage"
        return self.record
