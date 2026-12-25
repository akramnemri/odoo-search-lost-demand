"""`shop eval detection` (Task 8.0c): protocol §5.2 and §5.3 on a small run whose answer is counted "
"by hand."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import lost_demand_cases as cases
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from conftest import REPO_ROOT

from shoptools.eval import detection, hidden
from shoptools.eval.detection import GridRow, Observed, QueryScore, StockScore
from shoptools.eval.hidden import DetectionEvalError
from shoptools.events import EsResponse

START = datetime(2027, 1, 2, 11, 0, 0, tzinfo=UTC)
RUN_ID = "shoppers-detection-20270102T110000Z"
CONTROL_ID = "shoppers-detection-20270102T130000Z"
SERVICE, SHOP_EVENTS = detection.load_services(REPO_ROOT)
# The events of this file are counted by hand for these values, not for the shop's defaults.
BY_HAND = SERVICE.DetectionSettings(
    zero_result_min_searches=3,
    unsatisfied_min_searches=5,
    unsatisfied_min_rate=0.6,
    out_of_stock_min_score=10,
)
S = [letter * 64 for letter in "abcdef"]


def minute(value: float, start: datetime = START) -> datetime:
    return start + timedelta(minutes=value)


def run_events(run_id: str = RUN_ID, start: datetime = START, missing: bool = True) -> list[dict[str, Any]]:
    """Ten minutes. Hidden: "red lamp" (P1, P2) and "blue mug" (P3). Dev query with an out-of-stock product
    (P5): "green sofa". Dev query with neither: "old clock". Test query: "test words". Typo: "red lmap"."""
    built: list[dict[str, Any]] = []

    def searches(query: str, minutes: list[float], results: int = 5, clicked: int = 0) -> None:
        for number, moment in enumerate(minutes):
            found = cases.search(minute(moment, start), S[number % len(S)], query, results)
            built.append(found)
            if number < clicked:
                at = minute(moment + 0.5, start)
                built.append(cases.click(at, S[number], cases.search_id(found), product=4))

    if missing:
        searches("red lamp", [0.5, 1, 1.5, 2, 2.5])  # five unanswered: reported from minute 5 (b = 5)
        searches("blue mug", [1, 2, 3, 6])  # four: only reported with b <= 4
    searches("red lmap", [0.2, 0.4, 0.6], results=0)  # a typo, three times: a wrong flag
    searches("green sofa", [1, 1.1, 1.2, 1.3, 1.4, 1.5], clicked=1)  # 5 of 6 unanswered: a right flag
    searches("old clock", [2, 2.1, 2.2, 2.3, 2.4])  # a wrong flag
    searches("test words", [2, 2.1, 2.2, 2.3, 2.4])  # a test query
    for number in range(3):
        built.append(cases.add(minute(3, start), S[number], 5))  # P5, out of stock: score 15
    built.append(cases.view(minute(3, start), S[0], 6))  # P6, out of stock: seen, score 1
    for event in built:
        event["labels"] = {"run_id": run_id}
    return built


class FakeCluster:
    def __init__(self, documents: list[dict[str, Any]]) -> None:
        self.index = cases.FakeEventIndex(documents)
        self.stock = {4: 7.0, 5: 0.0, 6: 0.0}
        self.stock_requests = 0

    def __call__(self, method: str, path: str, body: Any = None) -> EsResponse:
        if path == "/shop-events/_search":
            return EsResponse(200, self.index.search(body))
        if path == "/shop-events/_count":
            clauses = body["query"]["bool"]["filter"]
            count = sum(
                all(cases._matches(event, clause) for clause in clauses) for event in self.index.events
            )
            return EsResponse(200, {"count": count})
        assert (method, path) == ("POST", "/shop-products/_search")
        self.stock_requests += 1
        [ids, _storable] = body["query"]["bool"]["filter"]
        found = [i for i in ids["terms"]["template_id"] if i in self.stock]
        hits = [{"_source": {"template_id": i, "free_qty": self.stock[i]}} for i in found]
        return EsResponse(200, {"hits": {"hits": hits}})


def truth() -> detection.Truth:
    return detection.build_truth(
        {1: "red lamp", 2: "blue mug", 3: "green sofa", 4: "old clock"},
        {1: {"P1", "P2"}, 2: {"P3"}, 3: {"P4", "P5"}, 4: {"P4"}},
        {"P1", "P2", "P3"},
        {"P5", "P6"},
        ["test words"],
    )


def observed(minutes: int = 10, documents: list[dict[str, Any]] | None = None) -> Observed:
    index = cases.FakeEventIndex(run_events() if documents is None else documents)
    return detection.observe(SERVICE, index.search, START, minutes, 120)


def score(minutes: int = 10, **settings: Any) -> QueryScore:
    seen = observed(minutes)
    flagged = detection.flagged_queries(SERVICE, seen, replace(BY_HAND, **settings))
    return detection.score_queries(truth(), seen, flagged)


def test_recall_and_precision_counted_by_hand() -> None:
    result = score()
    # flagged: red lamp, green sofa (right); old clock, red lmap (wrong); test words (set aside)
    assert result.flags == {"hidden": 1, "out_of_stock": 1, "other": 1, "unknown": 1, "set_aside": 1}
    assert (result.counted, result.detected, result.counted_queries) == (3, 2, 2)  # P3 is missed
    assert (result.right, result.reported) == (2, 4)
    assert result.recall == pytest.approx(2 / 3) and result.precision == pytest.approx(0.5)
    assert result.f1 == pytest.approx(2 * 0.5 * (2 / 3) / (0.5 + 2 / 3))


def test_a_product_counts_from_three_searches_in_the_window() -> None:
    assert score(minutes=2).counted == 2  # red lamp at 0.5, 1 and 1.5; blue mug only once before minute 2
    assert score(minutes=5).counted == 3


def test_no_flag_and_no_counted_product_give_no_ratio() -> None:
    empty = detection.score_queries(truth(), observed(documents=[]), set())
    assert (empty.recall, empty.precision, empty.f1) == (None, None, 0.0)


def test_a_text_shared_by_two_queries_targets_what_either_does() -> None:
    shared = detection.build_truth({1: "<phone>", 2: "<phone>"}, {1: {"P1"}, 2: {"P9"}}, {"P1"}, set())
    assert shared.kind("<phone>") == "hidden"
    assert shared.hidden_queries == {"P1": frozenset({"<phone>"})}


def test_grid_is_the_protocols_and_lower_b_finds_more() -> None:
    rows = detection.query_grid(SERVICE, truth(), observed())
    assert len(rows) == 18
    assert {(row.a, row.b, row.r) for row in rows} == {
        (a, b, r) for a in (2, 3) for b in (3, 4, 5) for r in (0.5, 0.6, 0.7)
    }
    recall = {row.b: row.score.recall for row in rows}
    assert recall[5] == pytest.approx(2 / 3) and recall[4] == recall[3] == 1.0
    # b = 3 and b = 4 give the same F1 and precision: the higher b, then the higher r and a
    best = detection.choose_queries(rows)
    assert (best.a, best.b, best.r) == (3, 4, 0.7)


def test_ties_go_to_precision_first() -> None:
    def row(a: int, b: int, precision: float, f1: float) -> GridRow:
        return GridRow(a, b, 0.5, QueryScore(10, 1, 1, 1, 1.0, 1, 1, precision, f1, {}))

    assert detection.choose_queries([row(3, 5, 0.6, 0.7), row(2, 3, 0.8, 0.7)]).b == 3
    assert detection.choose_queries([row(3, 5, 0.6, 0.7), row(2, 3, 0.8, 0.6)]).b == 5


def test_out_of_stock_signal() -> None:
    demand = SERVICE.demand_tallies(
        cases.FakeEventIndex(run_events()).search, SERVICE.Window(START, minute(10))
    )
    stock = {4: 7.0, 5: 0.0, 6: 0.0}
    rows = [
        detection.score_stock(
            SERVICE, demand, stock, frozenset({5, 6}), SERVICE.DetectionSettings(out_of_stock_min_score=c)
        )
        for c in detection.GRID_C
    ]
    # P5 is reported at every c (score 15), P6 never (one view); P4 has demand but stock
    assert [(row.seen, row.detected, row.reported) for row in rows] == [(2, 1, 1)] * 3
    assert rows[0].recall == 0.5 and rows[0].precision == 1.0
    assert detection.choose_stock(rows).c == 15  # equal F1: the higher c
    better = StockScore(5, 2, 2, 1.0, 2, 1.0, 1.0)
    assert detection.choose_stock([*rows, better]).c == 5


def test_first_flags_and_misses() -> None:
    windows = [observed(5), observed(10)]
    settings = BY_HAND
    flagged = [detection.flagged_queries(SERVICE, one, settings) for one in windows]
    # P1 and P2 are reported at minute 5, after five searches; P3 never
    first = detection.first_flags(truth(), windows, flagged)
    assert (first.products, first.median_minutes, first.median_searches) == (2, 5, 5)
    [miss] = detection.misses(truth(), windows[-1], flagged[-1], settings)
    assert (miss.product, miss.searches, miss.counted) == ("P3", 4, True)
    assert miss.reason == "below b: too few unsatisfied searches"
    early = detection.misses(truth(), observed(2), set(), settings)
    assert [m.reason for m in early if m.product == "P3"] == ["not searched enough"]
    assert detection.first_flags(truth(), windows, [set(), set()]).median_minutes is None


def test_a_search_in_the_last_two_minutes_is_counted_but_not_judged() -> None:
    late = [cases.search(minute(9), S[n], "red lamp", 5) for n in range(5)]
    seen = observed(documents=late)
    assert seen.searches == {"red lamp": 5} and seen.unsatisfied == {}
    reason = detection.miss_reason("red lamp", seen, BY_HAND)
    assert reason == "every search answered or too recent"


# --- the command, from the run folder to the table ---

SLICE: Mapping[str, list[dict[str, Any]]] = {
    "queries-dev": [
        {"query_id": 1, "query": "Red lamp!"},
        {"query_id": 2, "query": "blue mug"},
        {"query_id": 3, "query": "green sofa"},
        {"query_id": 4, "query": "old clock"},
    ],
    "queries-test": [{"query_id": 9, "query": "test words"}],
    "qrels": [
        {"query_set": s, "query_id": q, "product_id": p, "esci_label": label, "gain": 1.0}
        for s, q, p, label in (
            ("dev", 1, "P1", "E"),
            ("dev", 1, "P2", "E"),
            ("dev", 1, "P3", "S"),
            ("dev", 2, "P3", "E"),
            ("dev", 3, "P4", "E"),
            ("dev", 3, "P5", "E"),
            ("dev", 4, "P4", "E"),
            ("test", 9, "P7", "E"),
        )
    ],
    "out-of-stock": [{"product_id": p, "category": "x"} for p in ("P5", "P6")],
    "hidden-dev": [
        {"query_id": q, "product_id": p, "query_category": "x"} for q, p in ((1, "P1"), (1, "P2"), (2, "P3"))
    ],
    "hidden-test": [{"query_id": 9, "product_id": "P7", "query_category": "x"}],
    "odoo_id_map": [{"product_id": f"P{n}", "template_id": n, "variant_id": n} for n in range(1, 8)],
}


def write_run(repo: Path, run_id: str, start: datetime, dirty: bool = False, minutes: int = 10) -> None:
    folder = repo / "results" / run_id
    folder.mkdir(parents=True)
    pages = 28 if run_id == RUN_ID else 19
    meta = {
        "run_id": run_id,
        "started_at": hidden.utc_text(start),
        "ended_at": hidden.utc_text(minute(minutes + 1, start)),
        "git_sha": "a" * 40,
        "git_dirty": dirty,
        "config": {
            "profile": {"run_time_s": minutes * 60, "warmup_s": 0, "shopper_variant": ""},
            "traffic_stream": "traffic-1",
        },
        "results": [{"name": "/shop?search=[q]", "requests": pages, "failures": 0}],
    }
    (folder / "run.json").write_text(json.dumps(meta), encoding="utf-8")


def write_hide(repo: Path, hidden_set: str) -> None:
    folder = repo / "results" / "hide-x"
    folder.mkdir(parents=True)
    times = ["2027-01-02T10:00:00Z", "2027-01-02T10:01:00Z", "2027-01-02T12:00:00Z", "2027-01-02T12:01:00Z"]
    record = hidden.HideRecord(hidden_set, [1, 2, 3], [], *times)
    (folder / "hide.json").write_text(json.dumps(vars(record)), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    processed = tmp_path / "data" / "processed"
    processed.mkdir(parents=True)
    outputs = {}
    for name, rows in SLICE.items():
        path = processed / f"{name}.parquet"
        pq.write_table(pa.Table.from_pylist(rows), path)
        outputs[path.name] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    (processed / "slice-manifest.json").write_text(json.dumps({"outputs": outputs}), encoding="utf-8")
    monkeypatch.setattr(detection.snapshot, "git_sha", lambda _root: "b" * 40)
    write_run(tmp_path, RUN_ID, START)
    return tmp_path


def test_scores_a_dev_campaign(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_hide(repo, "hidden-dev")
    # another run, a human search and an evaluation search of the same minutes must not count
    others = run_events("shoppers-other")
    cluster = FakeCluster([*run_events(), *others, cases.search(minute(1), S[0], "red lamp", 5)])
    assert detection.run_detection(repo, RUN_ID, "hidden-dev", es=cluster) == 0
    assert capsys.readouterr().err == ""
    saved = json.loads((repo / "results" / RUN_ID / "detection.json").read_text(encoding="utf-8"))
    assert (saved["settings"]["unsatisfied_min_searches"], len(saved["grid"])) == (4, 18)
    assert [point["minutes"] for point in saved["curve"]] == [5, 10]
    assert (saved["curve"][-1]["recall"], saved["curve"][-1]["right"]) == (1.0, 3)
    assert saved["curve"][-1]["flags"]["set_aside"] == 1
    table = (repo / "results/summary/detection-hidden-dev-traffic-1.md").read_text(encoding="utf-8")
    assert "| Recall (hidden products) | 1.000 | 3 of 3 products" in table
    assert "a = 3, b = 4, r = 0.7, c = 15" in table and table.count("chosen") == 2
    assert "1 test queries set aside" in table

    # a second scoring reads the stock kept from the first, whatever happened to the shop since
    cluster.stock = {}
    assert detection.run_detection(repo, RUN_ID, "hidden-dev", es=cluster) == 0
    assert cluster.stock_requests == 1
    again = json.loads((repo / "results" / RUN_ID / "detection.json").read_text(encoding="utf-8"))
    assert again == saved


def test_dev_scoring_does_not_keep_test_judgments(repo: Path) -> None:
    found, _ = detection.read_truth(repo, "hidden-dev", SHOP_EVENTS)
    assert found.kind("test words") == "set_aside" and found.kind("red lamp") == "hidden"


def test_test_set_and_control_are_closed_before_the_freeze(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("hidden-test", "none"):
        assert detection.run_detection(repo, RUN_ID, name, es=FakeCluster([])) == 1
        assert "closed until the configuration freeze" in capsys.readouterr().err


def test_excess_flags_against_the_control(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hidden, "is_frozen", lambda _root: True)
    write_hide(repo, "hidden-test")
    control_start = START + timedelta(hours=2)
    write_run(repo, CONTROL_ID, control_start)
    cluster = FakeCluster([*run_events(), *run_events(CONTROL_ID, control_start, missing=False)])
    assert detection.run_detection(repo, RUN_ID, "hidden-test", CONTROL_ID, es=cluster) == 0
    saved = json.loads((repo / "results" / RUN_ID / "detection.json").read_text(encoding="utf-8"))
    # red lamp and blue mug are the two flags more (b = 3, frozen), in ten minutes
    assert (saved["excess"]["flags"], saved["excess"]["control_flags"]) == (6, 4)
    assert saved["excess"]["per_hour"] == pytest.approx(12.0)
    assert saved["grid"] == []  # the thresholds are frozen
    assert saved["curve"][-1]["flags"]["hidden"] == 2  # "test words" is judged now


@pytest.mark.parametrize(("scored", "during"), [("hidden-dev", None), ("hidden-dev", "hidden-test")])
def test_refuses_a_run_with_another_hidden_set(
    repo: Path, capsys: pytest.CaptureFixture[str], scored: str, during: str | None
) -> None:
    if during:
        write_hide(repo, during)
    assert detection.run_detection(repo, RUN_ID, scored, es=FakeCluster(run_events())) == 1
    assert f"the hidden set was {during or 'none'}, not {scored}" in capsys.readouterr().err


def test_a_dirty_run_or_missing_events_are_said(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_hide(repo, "hidden-dev")
    other = "shoppers-detection-20270102T110001Z"
    write_run(repo, other, START, dirty=True)
    assert detection.run_detection(repo, other, "hidden-dev", es=FakeCluster(run_events(other)[:-6])) == 0
    error = capsys.readouterr().err
    assert "clean commit" in error and "19 answered search pages" in error
    assert not (repo / "results" / "summary").exists()


def test_curve_steps() -> None:
    def steps(minutes: int) -> list[int]:
        return detection.Run("r", START, minutes, "", "", False, "", "", 0).steps

    assert steps(45) == list(range(5, 50, 5))
    assert steps(20) == [5, 10, 15, 20] and steps(12) == [5, 10, 12] and steps(2) == [2]


@pytest.mark.parametrize("run_id", ["", "..", "../x", "nothing-here"])
def test_bad_run_ids(tmp_path: Path, run_id: str) -> None:
    with pytest.raises(DetectionEvalError):
        detection.read_run(tmp_path, run_id)
