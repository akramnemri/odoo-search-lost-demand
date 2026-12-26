"""`shop eval figures`: the figures of `docs/evaluation/results.md`, as SVG from the run folders (Task 8.6).

Two figures, without a plotting library: NDCG@10 per engine with its 95 % interval, on the queries as written
and with typing mistakes; recall of the lost-demand detection over time, one line per campaign.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from html import escape
from pathlib import Path
from typing import Any

from shoptools import snapshot
from shoptools.data import slice_builder
from shoptools.eval import metrics

FOLDER = Path("results") / "summary" / "figures"
BLUE, ORANGE = "#257de0", "#f47230"
INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
ENGINES = {
    "odoo": "Odoo's own search",
    "es_plain": "Elasticsearch, basic",
    "es_tuned": "Our tuned search",
    "es_tuned_stock": "Tuned, in stock first",
}
RECALL_TARGET = 0.8


class FigureError(RuntimeError):
    pass


def _text(x: float, y: float, text: str, size: int = 12, ink: str = QUIET, anchor: str = "start") -> str:
    # A white edge keeps a label readable where it crosses a line.
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{ink}" text-anchor="{anchor}" '
        f'paint-order="stroke" stroke="{SURFACE}" stroke-width="3">{escape(text)}</text>'
    )


def _line(x1: float, y1: float, x2: float, y2: float, ink: str, width: float = 1, dash: str = "") -> str:
    dashed = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{ink}" '
        f'stroke-width="{width}"{dashed}/>'
    )


def _svg(width: int, height: int, title: str, subtitle: str, parts: Sequence[str]) -> str:
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
            f'height="{height}" role="img" font-family="Segoe UI, Helvetica, Arial, sans-serif">',
            f"<title>{escape(title)}</title>",
            f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>',
            _text(24, 32, title, 16, INK),
            _text(24, 52, subtitle),
            *parts,
            "</svg>",
            "",
        ]
    )


def _legend(items: Mapping[str, str], x: float, y: float) -> list[str]:
    parts = []
    for name, color in items.items():
        parts += [
            f'<rect x="{x:.1f}" y="{y - 10:.1f}" width="12" height="12" rx="2" fill="{color}"/>',
            _text(x + 18, y, name),
        ]
        x += 40 + 6.6 * len(name)
    return parts


def ndcg_figure(series: Mapping[str, Mapping[str, metrics.Interval]]) -> str:
    left, right, top, bar, gap = 180, 640, 104, 16, 26
    scale = (right - left) / 0.7
    engines = [engine for engine in ENGINES if all(engine in one for one in series.values())]
    bottom = top + len(engines) * (2 * bar + 2 + gap) - gap + 10
    parts = _legend(dict(zip(series, (BLUE, ORANGE), strict=True)), left, 80)
    for tick in range(8):
        x = left + tick / 10 * scale
        parts += [
            _line(x, top - 8, x, bottom, GRID),
            _text(x, bottom + 18, f"{tick / 10:.1f}", anchor="middle"),
        ]
    y = float(top)
    for engine in engines:
        parts.append(_text(left - 12, y + bar + 5, ENGINES[engine], 13, INK, "end"))
        for intervals, color in zip(series.values(), (BLUE, ORANGE), strict=True):
            found = intervals[engine]
            end, middle = left + found.mean * scale, y + bar / 2
            low, high = left + found.low * scale, left + found.high * scale
            radius = min(4.0, end - left)
            parts += [
                f'<path d="M{left} {y:.1f}H{end - radius:.1f}Q{end:.1f} {y:.1f} {end:.1f} {y + radius:.1f}'
                f'V{y + bar - radius:.1f}Q{end:.1f} {y + bar:.1f} {end - radius:.1f} {y + bar:.1f}H{left}Z" '
                f'fill="{color}"/>',
                _line(low, middle, high, middle, INK, 1.5),
                _line(low, middle - 4, low, middle + 4, INK, 1.5),
                _line(high, middle - 4, high, middle + 4, INK, 1.5),
                _text(high + 8, middle + 4, f"{found.mean:.3f}", 12, INK),
            ]
            y += bar + 2
        y += gap - 2
    return _svg(
        700,
        int(bottom + 36),
        "Search quality on the 700 test queries",
        "NDCG@10, higher is better; the black line is the 95 % confidence interval",
        parts,
    )


def recall_figure(curves: Mapping[str, Sequence[tuple[int, float]]], noisy: str) -> str:
    left, right, top, bottom = 64, 600, 104, 384
    longest = max(minute for points in curves.values() for minute, _ in points)

    def at(minute: float, recall: float) -> tuple[float, float]:
        return left + minute / longest * (right - left), bottom - recall * (bottom - top)

    parts = _legend({"usual shoppers": BLUE, "noisy shoppers": ORANGE}, left, 80)
    for tick in range(0, 101, 20):
        y = at(0, tick / 100)[1]
        parts += [_line(left, y, right, y, GRID), _text(left - 8, y + 4, f"{tick} %", anchor="end")]
    for minute in range(0, longest + 1, 5):
        parts.append(_text(at(minute, 0)[0], bottom + 18, str(minute), anchor="middle"))
    parts.append(_text((left + right) / 2, bottom + 38, "minutes of traffic", anchor="middle"))
    y = at(0, RECALL_TARGET)[1]
    parts += [
        _line(left, y, right, y, QUIET, 1.5, "6 4"),
        _text(right + 8, y + 4, f"target {100 * RECALL_TARGET:.0f} %"),
    ]
    labels = []
    for name, points in curves.items():
        color = ORANGE if name == noisy else BLUE
        spots = [at(minute, recall) for minute, recall in points]
        path = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in spots)
        x, y = spots[-1]
        parts += [
            f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>',
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{color}" stroke="{SURFACE}" stroke-width="2"/>',
        ]
        labels.append(_text(x + 9, y + 4, f"{name}: {100 * points[-1][1]:.0f} %", 12, INK))
    return _svg(
        700,
        440,
        "Hidden products found over time",
        "Recall over the hidden products searched at least 3 times so far; one line per campaign",
        [*parts, *labels],
    )


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise FigureError(f"cannot read {path}: {error}") from error


def read_intervals(repo_root: Path, run_id: str) -> dict[str, metrics.Interval]:
    """The interval of each engine, with the seeded stream of the NDCG table: the same numbers."""
    folder = repo_root / "results" / run_id
    seed = _json(folder / "run.json")["seed"]
    return {
        engine: metrics.bootstrap_interval(
            [row["ndcg"] for row in rows if row["ndcg"] is not None],
            slice_builder.derived_rng(seed, f"ndcg-bootstrap:{engine}"),
        )
        for engine, rows in _json(folder / "scores.json")["http"].items()
    }


def read_curve(repo_root: Path, run_id: str) -> list[tuple[int, float]]:
    found = _json(repo_root / "results" / run_id / "detection.json")["curve"]
    return [(point["minutes"], point["recall"]) for point in found if point["recall"] is not None]


def run_figures(repo_root: Path, test: str, typo: str, campaigns: Sequence[str]) -> int:
    """`campaigns`: the run IDs of D3, D4, D5 and D6, in that order."""
    try:
        if len(campaigns) != 4:
            raise FigureError("--detection needs the four runs D3 D4 D5 D6")
        names = [f"D{number}" for number in range(3, 7)]
        figures = {
            "ndcg-test.svg": ndcg_figure(
                {
                    "as written": read_intervals(repo_root, test),
                    "with a typing mistake": read_intervals(repo_root, typo),
                }
            ),
            "detection-recall.svg": recall_figure(
                {name: read_curve(repo_root, run_id) for name, run_id in zip(names, campaigns, strict=True)},
                noisy=names[-1],
            ),
        }
    except FigureError as error:
        print(f"shop eval figures: {error}", file=sys.stderr)
        return 1
    if snapshot.git_sha(repo_root).endswith("-dirty"):
        print("shop eval figures: not written: the working copy has changes", file=sys.stderr)
        return 1
    (repo_root / FOLDER).mkdir(parents=True, exist_ok=True)
    for name, text in figures.items():
        (repo_root / FOLDER / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"Figure: {(FOLDER / name).as_posix()}")
    return 0
