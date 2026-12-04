"""`shop probe events` without the stack (Task 4.6): fake shop page, fake event stream, fake clock."""

from __future__ import annotations

import json
import string
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from services import events as module_events
from shoptools import probe_events
from shoptools.doctor.system import HttpResponse
from shoptools.probe import ProbeError
from shoptools.probe_events import Observation, PageAnswer

RUN = "probe-events-20261204T100000Z"


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeStream:
    """Finds a word's event after `after` searches of the stream."""

    def __init__(self, after: int = 3, source: dict[str, Any] | None = None) -> None:
        self.after = after
        self.calls: dict[str, int] = {}
        self.paths: list[str] = []
        self.source = source or {
            "@timestamp": "2026-12-04T10:00:00.100Z",
            "event": {"ingested": "2026-12-04T10:00:00.350123456Z"},
            "traffic": "probe",
            "labels": {"run_id": RUN},
        }

    def __call__(self, path: str) -> HttpResponse:
        self.paths.append(path)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)["q"][0]
        word = query.split('"')[1]
        self.calls[word] = self.calls.get(word, 0) + 1
        hits = [{"_source": self.source}] if self.calls[word] >= self.after else []
        return HttpResponse(200, json.dumps({"hits": {"hits": hits}}))


def page(word: str) -> PageAnswer:
    return PageAnswer(200, "es_tuned_stock")


def test_words_are_unique_letters_and_survive_masking_and_normalization() -> None:
    words = {probe_events.query_word() for _ in range(500)}
    assert len(words) == 500
    for word in words:
        assert word.startswith("probe") and len(word) == 17
        assert set(word) <= set(string.ascii_lowercase)
        stored = module_events.stored_query(word)
        assert stored == word
        assert module_events.normalize_query(stored) == word


def test_delay_runs_from_request_sent_to_event_found() -> None:
    clock, stream = FakeClock(), FakeStream(after=3)

    def slow_page(word: str) -> PageAnswer:
        clock.now += 0.5  # the page itself
        return page(word)

    observation = probe_events.probe_one(slow_page, stream, "probeabc", 30.0, RUN, clock, clock.sleep)
    # page 0.5 s, then found on the 3rd search of the stream (two 0.2 s waits)
    assert observation == Observation("probeabc", 0.5, "es_tuned_stock", 0.9, 0.25)
    assert stream.paths[0].startswith("shop-events/_search?")


def test_an_event_never_found_is_a_timeout_not_dropped() -> None:
    clock, stream = FakeClock(), FakeStream(after=10**6)
    observation = probe_events.probe_one(page, stream, "probexyz", 2.0, RUN, clock, clock.sleep)
    assert observation.delay_seconds is None
    assert observation.ingest_seconds is None
    assert clock.now >= 102.0


@pytest.mark.parametrize(
    "source",
    [
        {"traffic": "human", "labels": {"run_id": RUN}},
        {"traffic": "probe", "labels": {"run_id": "other-run"}},
        {"traffic": "probe"},
    ],
)
def test_an_event_without_probe_tags_stops_the_run(source: dict[str, Any]) -> None:
    clock = FakeClock()
    with pytest.raises(ProbeError, match="load-test key"):
        probe_events.probe_one(page, FakeStream(1, source), "probeabc", 5.0, RUN, clock, clock.sleep)


def test_a_page_without_the_engine_header_stops_the_run() -> None:
    clock = FakeClock()
    with pytest.raises(ProbeError, match="load-test key"):
        probe_events.probe_one(
            lambda w: PageAnswer(200, None), FakeStream(), "probeabc", 5.0, RUN, clock, clock.sleep
        )
    with pytest.raises(ProbeError, match="HTTP 500"):
        probe_events.probe_one(
            lambda w: PageAnswer(500, None), FakeStream(), "probeabc", 5.0, RUN, clock, clock.sleep
        )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-04T10:00:00.350123456Z", datetime(2026, 12, 4, 10, 0, 0, 350123, tzinfo=UTC)),
        ("2026-12-04T10:00:00Z", datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)),
        ("2026-12-04T10:00:00.1+00:00", datetime(2026, 12, 4, 10, 0, 0, 100000, tzinfo=UTC)),
        ("not a date", None),
        (None, None),
    ],
)
def test_elasticsearch_dates_are_read(value: Any, expected: datetime | None) -> None:
    assert probe_events.parse_time(value) == expected


def test_summary_counts_timeouts_and_adds_the_kibana_refresh() -> None:
    observations = [Observation(f"w{i}", 0.1, "es_tuned_stock", 1.0 + i / 10, 0.2) for i in range(19)]
    observations.append(Observation("late", 0.3, "odoo_fallback", None, None))
    stats = probe_events.summarize(observations)
    assert (stats["events"], stats["found"], stats["timeouts"]) == (20, 19, 1)
    assert (stats["p50"], stats["p95"], stats["max"]) == (1.9, 2.8, 2.8)
    assert stats["within_target"] == 19
    assert stats["kibana_p95"] == 7.8
    assert stats["engines"] == {"es_tuned_stock": 19, "odoo_fallback": 1}
    assert (stats["ingest_p50"], stats["ingest_p95"], stats["page_p50"]) == (0.2, 0.2, 0.1)


def test_run_writes_the_run_folder_and_the_table(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("ODOO_DB_NAME=shop\nPOSTGRES_PASSWORD=x\n", encoding="utf-8")
    output: list[str] = []
    times = iter([datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC), datetime(2026, 12, 4, 10, 5, 0, tzinfo=UTC)])
    stream = FakeStream(after=1)
    stream.source["labels"] = {"run_id": RUN}
    sent: list[str] = []

    def search(word: str) -> PageAnswer:
        sent.append(word)
        return page(word)

    code = probe_events.run_probe(tmp_path, 3, 5.0, output.append, search, stream, lambda: next(times))
    assert code == 0, "".join(output)
    assert len(sent) == probe_events.WARMUP + 3 and len(set(sent)) == len(sent)
    folder = tmp_path / "results" / RUN
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert meta["stats"]["events"] == 3 and len(meta["warmup_observations"]) == probe_events.WARMUP
    assert meta["command"] == "uv run shop probe events --count 3 --timeout 5"
    assert len(json.loads((folder / "observations.json").read_text(encoding="utf-8"))) == 3
    table = (tmp_path / probe_events.SUMMARY_FILE).read_text(encoding="utf-8")
    assert f"results/{RUN}/" in table and "| 3 | 3 | 0 |" in table


def test_the_shop_request_carries_the_probe_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Response:
        status = 200
        headers = {"X-Lost-Demand-Engine-Used": "es_tuned_stock"}

        def read(self) -> bytes:
            return b""

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    class Opener:
        def open(self, request: Any, timeout: float) -> Response:
            seen["url"], seen["headers"] = request.full_url, dict(request.header_items())
            return Response()

    monkeypatch.setattr(probe_events.urllib.request, "build_opener", lambda *handlers: Opener())
    key = "secret-key"  # pragma: allowlist secret
    answer = probe_events.shop_searcher(key, RUN, "http://shop")("probeabc")
    assert answer == PageAnswer(200, "es_tuned_stock")
    assert seen["url"] == "http://shop/shop?search=probeabc"
    headers = {k.lower(): v for k, v in seen["headers"].items()}
    assert headers["x-lost-demand-key"] == "secret-key"  # pragma: allowlist secret
    assert headers["x-lost-demand-traffic"] == "probe"
    assert headers["x-lost-demand-run"] == RUN
