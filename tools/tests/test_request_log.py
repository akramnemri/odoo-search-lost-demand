"""The request log of a run and its measured window (Task 8.0b), without Locust."""

from __future__ import annotations

from pathlib import Path

import pytest

from shoptools import request_log
from shoptools.request_log import LoggedRequest, RequestLogError


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_offsets_count_from_the_start_of_the_test_to_the_start_of_the_request(tmp_path: Path) -> None:
    clock, path = Clock(), tmp_path / request_log.FILE_NAME
    log = request_log.RequestLogWriter(path, clock)
    clock.now = 1010.0  # Locust loads the file, then the test starts
    log.restart()
    clock.now = 1013.0
    log.on_request(
        request_type="GET", name="/shop?search=[q]", response_time=500.0, exception=None, response_length=9
    )
    log.on_request(request_type="POST", name="/a, b", response_time=1000.0, exception=ValueError("x"))
    log.close()
    log.on_request(request_type="GET", name="/late", response_time=1.0)  # after the end: ignored
    assert request_log.read_requests(path) == [
        LoggedRequest(2.5, "GET", "/shop?search=[q]", 500.0, False),
        LoggedRequest(2.0, "POST", "/a, b", 1000.0, True),
    ]


def test_percentile_is_the_nearest_rank() -> None:
    values = [float(value) for value in range(1, 101)]
    assert [request_log.percentile(values, share) for share in (0.5, 0.95, 0.99, 1.0)] == [50, 95, 99, 100]
    assert request_log.percentile([7.0], 0.95) == 7
    with pytest.raises(ValueError, match="no values"):
        request_log.percentile([], 0.5)


def test_window_keeps_the_requests_started_inside_it() -> None:
    requests = [
        LoggedRequest(9.99, "GET", "/a", 9000, False),  # warm-up
        LoggedRequest(10.0, "GET", "/a", 100, False),
        LoggedRequest(19.99, "GET", "/a", 300, True),  # started inside, however late it ends
        LoggedRequest(15.0, "POST", "/b", 50, False),
        LoggedRequest(20.0, "GET", "/a", 9000, False),  # after the run time
    ]
    rows = request_log.window_rows(requests, 10, 20)
    assert [(row.method, row.name, row.requests, row.failures) for row in rows] == [
        ("GET", "/a", 2, 1),
        ("POST", "/b", 1, 0),
        ("", request_log.AGGREGATED, 3, 1),
    ]
    assert (rows[0].p50_ms, rows[0].p95_ms, rows[0].average_ms, rows[0].requests_per_s) == (
        100,
        300,
        200,
        0.2,
    )
    assert request_log.window_rows(requests, 100, 200) == []
    with pytest.raises(ValueError, match="empty window"):
        request_log.window_rows(requests, 20, 20)


def test_broken_log_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "requests.csv"
    with pytest.raises(RequestLogError, match="cannot read"):
        request_log.read_requests(path)
    path.write_text("offset_s,name\n1.0,/a\n", encoding="utf-8")
    with pytest.raises(RequestLogError, match="cannot read"):
        request_log.read_requests(path)
