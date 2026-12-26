"""The analysis of failed queries and the figures of results.md, on made-up data."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from shoptools.eval import figures, metrics, misses, ndcg


@pytest.mark.parametrize(
    ("products", "value", "shared", "reason"),
    [
        ([], 0.0, True, misses.NOTHING),
        (["X"], 0.0, False, misses.WORDS),
        (["X"], 0.0, True, misses.ABSENT),
        (["X"] * 10 + ["E"], 0.0, True, misses.LOW),
        (["X"] * 9 + ["E"], 0.29, True, misses.WEAK),
        (["E"], 0.5, True, misses.GOOD),
    ],
)
def test_classes(products: list[str], value: float, shared: bool, reason: str) -> None:
    assert misses.classify(products, {"E"}, value, shared) == reason


QUERY_SET = ndcg.QuerySet(
    queries=[(1, "red lamp"), (2, "hats"), (3, "a|b lamp")],
    judgments={1: {"A": 1.0}, 2: {"B": 1.0, "C": 1.0}, 3: {"A": 1.0}},
    checksums={},
    titles={"A": "Lamp", "B": "Headwear", "C": "Cap"},
)


def test_worst_queries_and_effect_of_the_tuning() -> None:
    pages = {
        "es_plain": {1: ["A"], 2: [], 3: ["X", "A"]},
        "es_tuned": {1: ["X", "A"], 2: ["X"], 3: ["A"]},
    }
    found = {engine: misses.outcomes(one, QUERY_SET) for engine, one in pages.items()}
    text = misses.render("run-1", "test", found, "a" * 40)

    assert f"| {misses.NOTHING} | 1 | 0 |" in text
    assert f"| {misses.WORDS} | 0 | 1 |" in text
    assert "| **queries** | 3 | 3 |" in text
    assert "better on 1 queries, worse on 1 and equal on 1" in text
    assert "| red lamp | 1.000 | 0.631 | -0.369 |" in text
    assert "a\\|b lamp" in text


def test_figures_are_valid_svg_with_the_numbers() -> None:
    interval = metrics.Interval(0.5, 0.4, 0.6)
    zero = metrics.Interval(0.0, 0.0, 0.01)
    engines = {"odoo": zero, "es_plain": interval, "es_tuned": interval, "es_tuned_stock": interval}
    for text, expected in (
        (figures.ndcg_figure({"as written": engines, "with a typing mistake": engines}), "0.500"),
        (
            figures.recall_figure({"D3": [(5, 0.8), (45, 0.5)], "D6": [(5, 0.2), (20, 0.07)]}, "D6"),
            "D6: 7 %",
        ),
    ):
        assert ET.fromstring(text).tag.endswith("svg")
        assert expected in text


def _run_folder(repo: Path, run_id: str, **files: object) -> None:
    folder = repo / "results" / run_id
    folder.mkdir(parents=True)
    for name, found in files.items():
        (folder / f"{name}.json").write_text(json.dumps(found), encoding="utf-8")


def test_figures_from_the_run_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(figures.snapshot, "git_sha", lambda _: "a" * 40)
    rows = [{"query_id": n, "ndcg": n / 4} for n in range(5)] + [{"query_id": 9, "ndcg": None}]
    for run_id in ("t", "typo"):
        _run_folder(tmp_path, run_id, run={"seed": 1}, scores={"http": dict.fromkeys(figures.ENGINES, rows)})
    for number in range(3, 7):
        curve = [{"minutes": 5, "recall": None}, {"minutes": 10, "recall": 0.4}]
        _run_folder(tmp_path, f"d{number}", detection={"curve": curve})

    assert figures.run_figures(tmp_path, "t", "typo", ["d3", "d4", "d5", "d6"]) == 0
    assert "0.500" in (tmp_path / figures.FOLDER / "ndcg-test.svg").read_text(encoding="utf-8")
    assert figures.run_figures(tmp_path, "t", "typo", ["d3", "d4", "d5", "missing"]) == 1
    assert "cannot read" in capsys.readouterr().err

    monkeypatch.setattr(figures.snapshot, "git_sha", lambda _: "a" * 40 + "-dirty")
    assert figures.run_figures(tmp_path, "t", "typo", ["d3", "d4", "d5", "d6"]) == 1
