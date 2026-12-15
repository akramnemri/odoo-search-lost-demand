"""Shopper model of the virtual shoppers (FR11, Task 5.1; docs/ai/04_DATA_SEARCH_EVALUATION.md §9).

Plain Python, no Locust import: `loadtest/locustfile.py` drives HTTP, this module decides what a shopper
does, so the decisions are unit-tested in CI without installing Locust. Every choice takes a
`random.Random`, so a run is reproducible from its seed.

- Query choice: the traffic pool (dev + test queries, protocol §3) with Zipf-like popularity. Which query is
  popular is a seeded shuffle (stream `traffic-popularity`), the same for every shopper of a run.
- Typos: the same model as the test-typo set (`shoptools.data.typos`, protocol §6.3).
- Clicks: P = attractiveness(label) x 1/log2(position + 1), at most `max_clicks` per search; labels come from
  the qrels through the id map (ESCI product ID <-> Odoo template ID). A typo never changes the labels.

It is a simulation (report it as a threat to validity, protocol §10).
"""

from __future__ import annotations

import html
import math
import random
import re
import tomllib
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from typing import Any

from shoptools.data.slice_builder import derived_rng
from shoptools.data.typos import make_typo

MODEL_FILE = Path("loadtest") / "shopper_model.toml"
PROCESSED = Path("data") / "processed"
POOL_FILES = ("queries-dev.parquet", "queries-test.parquet")
LABELS = ("E", "S", "C", "I")
UNJUDGED = "unjudged"
POPULARITY_STREAM = "traffic-popularity"

# A result link of the module (Task 4.3): `/shop/<slug>-<template id>?sid=<search UUID>&pos=<position>`.
_RESULT_LINK = re.compile(r'href="(/shop/[^"?#]*?-(\d+)\?[^"]*?sid=[0-9a-fA-F-]{36}[^"]*?pos=(\d+)[^"]*)"')


class ShopperError(Exception):
    pass


@dataclass(frozen=True)
class ShopperModel:
    seed: int
    zipf_s: float
    typo_rate: float
    typo_min_letters: int
    zero_result_retry: float  # after zero results: try another query with this probability, else leave
    max_searches: int  # searches in one session, retries included
    attractiveness: Mapping[str, float]  # by ESCI label, plus "unjudged"
    max_clicks: int
    think_min_s: float
    think_max_s: float


@dataclass(frozen=True)
class PoolQuery:
    query_id: int
    text: str


@dataclass(frozen=True)
class ResultLink:
    template_id: int
    url: str  # path and query string, unescaped, ready to request
    position: int  # 1-based, across pages (the module's `pos`)


def _probability(value: Any, name: str) -> float:
    number = float(value)
    if not 0.0 <= number <= 1.0:
        raise ShopperError(f"{name} must be between 0 and 1, got {value}")
    return number


def parse_model(parsed: Mapping[str, Any]) -> ShopperModel:
    try:
        attractiveness = {
            label: _probability(parsed["click"]["attractiveness"][label], f"attractiveness.{label}")
            for label in (*LABELS, UNJUDGED)
        }
        model = ShopperModel(
            seed=int(parsed["seed"]),
            zipf_s=float(parsed["query"]["zipf_s"]),
            typo_rate=_probability(parsed["query"]["typo_rate"], "typo_rate"),
            typo_min_letters=int(parsed["query"]["typo_min_letters"]),
            zero_result_retry=_probability(parsed["query"]["zero_result_retry"], "zero_result_retry"),
            max_searches=int(parsed["query"]["max_searches"]),
            attractiveness=attractiveness,
            max_clicks=int(parsed["click"]["max_clicks"]),
            think_min_s=float(parsed["think_time"]["min_s"]),
            think_max_s=float(parsed["think_time"]["max_s"]),
        )
    except KeyError as error:
        raise ShopperError(f"shopper model: missing setting {error}") from error
    if model.zipf_s <= 0 or model.typo_min_letters < 1 or model.max_searches < 1 or model.max_clicks < 0:
        raise ShopperError("shopper model: zipf_s, typo_min_letters and max_searches must be positive")
    if not 0 <= model.think_min_s <= model.think_max_s:
        raise ShopperError("shopper model: think_time needs 0 <= min_s <= max_s")
    return model


def read_model(repo_root: Path) -> ShopperModel:
    with (repo_root / MODEL_FILE).open("rb") as handle:
        return parse_model(tomllib.load(handle))


def read_traffic_pool(repo_root: Path) -> tuple[list[PoolQuery], dict[int, dict[int, str]]]:
    """The traffic pool and, per query ID, the label of each judged Odoo template."""
    import pyarrow.parquet as pq  # only here: the decisions below need no pyarrow

    folder = repo_root / PROCESSED
    try:
        pool = [
            PoolQuery(int(row["query_id"]), str(row["query"]))
            for name in POOL_FILES
            for row in pq.read_table(folder / name, columns=["query_id", "query"]).to_pylist()
        ]
        template_of = {
            row["product_id"]: int(row["template_id"])
            for row in pq.read_table(
                folder / "odoo_id_map.parquet", columns=["product_id", "template_id"]
            ).to_pylist()
        }
        qrels = pq.read_table(
            folder / "qrels.parquet", columns=["query_id", "product_id", "esci_label"]
        ).to_pylist()
    except FileNotFoundError as error:
        raise ShopperError(
            f"{error.filename} is missing: build the slice first (`uv run shop data build-slice`)"
        ) from error
    labels: dict[int, dict[int, str]] = {}
    for row in qrels:
        template_id = template_of.get(row["product_id"])
        if template_id is not None:
            labels.setdefault(int(row["query_id"]), {})[template_id] = str(row["esci_label"])
    pool.sort(key=lambda query: query.query_id)  # the shuffle below must not depend on file order
    return pool, labels


class QuerySampler:
    """Zipf-like popularity over the pool: the query at popularity rank k has weight 1 / k^s."""

    def __init__(self, pool: Sequence[PoolQuery], s: float, seed: int) -> None:
        if not pool:
            raise ShopperError("the traffic pool is empty")
        self.ranked = list(pool)
        derived_rng(seed, POPULARITY_STREAM).shuffle(self.ranked)
        self._cumulative = list(accumulate(1.0 / (rank**s) for rank in range(1, len(self.ranked) + 1)))

    def draw(self, rng: random.Random) -> PoolQuery:
        point = rng.random() * self._cumulative[-1]
        return self.ranked[min(bisect_left(self._cumulative, point), len(self.ranked) - 1)]


def typed_text(query: PoolQuery, model: ShopperModel, rng: random.Random) -> str:
    """What the shopper types: the query, with one typo at the model's rate."""
    if rng.random() >= model.typo_rate:
        return query.text
    typo = make_typo(query.text, rng, model.typo_min_letters)
    return query.text if typo is None else typo.text


def click_probability(label: str, position: int, model: ShopperModel) -> float:
    if position < 1:
        raise ShopperError(f"positions start at 1, got {position}")
    return model.attractiveness.get(label, model.attractiveness[UNJUDGED]) / math.log2(position + 1)


def parse_result_links(page: str) -> list[ResultLink]:
    """The module's result links on a search page, one per product, in display order."""
    links: list[ResultLink] = []
    seen: set[int] = set()
    for match in _RESULT_LINK.finditer(page):
        template_id = int(match.group(2))
        if template_id not in seen:  # image and title link to the same product
            seen.add(template_id)
            links.append(ResultLink(template_id, html.unescape(match.group(1)), int(match.group(3))))
    return links


def choose_clicks(
    links: Sequence[ResultLink], labels: Mapping[int, str], model: ShopperModel, rng: random.Random
) -> list[ResultLink]:
    """Scan the results top-down; click each with its probability, stopping at `max_clicks`."""
    chosen: list[ResultLink] = []
    for link in links:
        if len(chosen) >= model.max_clicks:
            break
        label = labels.get(link.template_id, UNJUDGED)
        if rng.random() < click_probability(label, link.position, model):
            chosen.append(link)
    return chosen


def retries_after_zero_results(model: ShopperModel, rng: random.Random) -> bool:
    return rng.random() < model.zero_result_retry


def think_time(model: ShopperModel, rng: random.Random) -> float:
    return rng.uniform(model.think_min_s, model.think_max_s)


def shopper_rng(seed: int, run_id: str, shopper: int) -> random.Random:
    """One stream per shopper of a run: the same run ID and seed replay the same choices."""
    return derived_rng(seed, f"shopper:{run_id}:{shopper}")
