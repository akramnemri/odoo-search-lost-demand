"""The request log of a virtual-shopper run, and the statistics of its measured window (Task 8.0b, E3).

Locust's own statistics cover the whole run: the warm-up, the measured minutes and the last visits that end
after the run time, with fewer and fewer shoppers. Its `--reset-stats` option starts again once every shopper
has started (10 s for 50 shoppers), not after the 2-minute warm-up of protocol §7. So
`loadtest/locustfile.py` writes one row per request and
`shop shoppers run` computes the reported figures from the requests **started** in the window
[warm-up, run time). The log also lets a run be cut into parts later (before, during and after an outage, E7).

`offset_s` comes from a monotonic clock: the Docker/WSL wall clock steps back (docs/progress/STATUS.md).
`ended_at` (wall clock, UTC) is only there to find a request in the logs of the shop.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FILE_NAME = "requests.csv"
COLUMNS = ("offset_s", "ended_at", "method", "name", "response_ms", "failed")
AGGREGATED = "Aggregated"


class RequestLogError(Exception):
    pass


@dataclass(frozen=True)
class LoggedRequest:
    offset_s: float  # start of the request, in seconds since the start of the test
    method: str
    name: str
    response_ms: float
    failed: bool


@dataclass(frozen=True)
class WindowRow:
    method: str
    name: str
    requests: int
    failures: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    average_ms: float
    requests_per_s: float


class RequestLogWriter:
    """Writes one row per finished request; used by the Locust file, without importing Locust."""

    def __init__(self, path: Path, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._started = clock()
        self._handle = path.open("w", encoding="utf-8", newline="")
        self._rows = csv.writer(self._handle)
        self._rows.writerow(COLUMNS)

    def restart(self) -> None:
        """The test starts now: later offsets count from here."""
        self._started = self._clock()

    def on_request(
        self, request_type: str, name: str, response_time: float, exception: Any = None, **_: Any
    ) -> None:
        if self._handle.closed:  # a request that ends while Locust is quitting
            return
        offset = self._clock() - self._started - response_time / 1000
        self._rows.writerow(
            (
                f"{offset:.3f}",
                datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                request_type,
                name,
                f"{response_time:.1f}",
                int(exception is not None),
            )
        )

    def close(self) -> None:
        self._handle.close()


def read_requests(path: Path) -> list[LoggedRequest]:
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            return [
                LoggedRequest(
                    offset_s=float(row["offset_s"]),
                    method=row["method"],
                    name=row["name"],
                    response_ms=float(row["response_ms"]),
                    failed=row["failed"] == "1",
                )
                for row in csv.DictReader(handle)
            ]
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise RequestLogError(f"cannot read the request log {path}: {error}") from error


def percentile(ordered_values: Sequence[float], share: float) -> float:
    """Nearest rank: the smallest value with at least `share` of the values at or below it."""
    if not ordered_values:
        raise ValueError("no values")
    return ordered_values[max(1, math.ceil(share * len(ordered_values))) - 1]


def _row(method: str, name: str, requests: Sequence[LoggedRequest], seconds: float) -> WindowRow:
    times = sorted(request.response_ms for request in requests)
    return WindowRow(
        method=method,
        name=name,
        requests=len(requests),
        failures=sum(request.failed for request in requests),
        p50_ms=percentile(times, 0.50),
        p95_ms=percentile(times, 0.95),
        p99_ms=percentile(times, 0.99),
        average_ms=round(sum(times) / len(times), 1),
        requests_per_s=round(len(requests) / seconds, 3),
    )


def window_rows(requests: Iterable[LoggedRequest], start_s: float, end_s: float) -> list[WindowRow]:
    """One row per request name, then `Aggregated`, over the requests started in [start_s, end_s)."""
    if end_s <= start_s:
        raise ValueError(f"empty window: {start_s} to {end_s} s")
    groups: dict[tuple[str, str], list[LoggedRequest]] = {}
    for request in requests:
        if start_s <= request.offset_s < end_s:
            groups.setdefault((request.method, request.name), []).append(request)
    if not groups:
        return []
    seconds = end_s - start_s
    rows = [_row(method, name, group, seconds) for (method, name), group in sorted(groups.items())]
    everything = [request for group in groups.values() for request in group]
    return [*rows, _row("", AGGREGATED, everything, seconds)]
