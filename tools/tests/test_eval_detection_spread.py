"""The detection campaigns side by side (protocol §5.3)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from shoptools.eval import detection_spread


def _score(repo: Path, run_id: str, points: dict[int, tuple[float, float]], **changes: Any) -> None:
    curve = [
        {
            "minutes": minutes,
            "counted": 10,
            "detected": round(recall * 10),
            "counted_queries": 4,
            "recall": recall,
            "reported": 10,
            "right": round(precision * 10),
            "precision": precision,
            "f1": 2 * recall * precision / (recall + precision),
        }
        for minutes, (recall, precision) in points.items()
    ]
    found = {"hidden_set": "hidden-test", "curve": curve, "settings": {"b": 3}, "data": {"qrels": "x"}}
    folder = repo / "results" / run_id
    folder.mkdir(parents=True)
    (folder / "detection.json").write_text(json.dumps(found | changes), encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(detection_spread.snapshot, "git_sha", lambda _: "a" * 40)
    _score(tmp_path, "d3", {20: (0.5, 0.8), 45: (0.6, 0.7)})
    _score(tmp_path, "d4", {20: (0.2, 0.6)})
    _score(tmp_path, "d5", {20: (0.5, 0.7)})
    _score(tmp_path, "d6", {20: (0.1, 0.9)})
    return tmp_path


def test_spread_at_20_minutes_without_the_noisy_run(repo: Path) -> None:
    assert detection_spread.run_spread(repo, "d3", ["d4", "d5"], "d6") == 0
    text = (repo / detection_spread.SUMMARY_FILE).read_text(encoding="utf-8")

    assert "| D3 | `d3` | 45 | 0.600 (6 of 10)" in text
    assert "| D6 (noisy shoppers) | `d6` | 20 | 0.100 (1 of 10)" in text
    assert "| Recall | 0.200 | 0.400 | 0.500 |" in text
    assert "| Precision | 0.600 | 0.700 | 0.800 |" in text


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"settings": {"b": 4}}, "other thresholds or data"),
        ({"hidden_set": "hidden-dev"}, "not on hidden-test"),
        ({"curve": []}, "no point at 20 minutes"),
    ],
)
def test_runs_that_cannot_be_compared_are_refused(repo: Path, changes: Any, message: str, capsys) -> None:
    _score(repo, "other", {20: (0.5, 0.5)}, **changes)

    assert detection_spread.run_spread(repo, "d3", ["other", "d5"], "d6") == 1
    assert message in capsys.readouterr().err
    assert not (repo / detection_spread.SUMMARY_FILE).exists()


def test_a_run_not_scored_yet_is_refused(repo: Path, capsys) -> None:
    assert detection_spread.run_spread(repo, "d3", ["missing"], "d6") == 1
    assert "score the run first" in capsys.readouterr().err


def test_nothing_is_written_from_a_changed_folder(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(detection_spread.snapshot, "git_sha", lambda _: "a" * 40 + "-dirty")

    assert detection_spread.run_spread(repo, "d3", ["d4", "d5"], "d6") == 0
    assert not (repo / detection_spread.SUMMARY_FILE).exists()
