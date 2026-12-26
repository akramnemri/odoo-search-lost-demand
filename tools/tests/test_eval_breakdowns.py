"""Subsets of the NDCG breakdowns (protocol §6.4)."""

from __future__ import annotations

import pytest

from shoptools.eval import breakdowns


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("batteries", "battery"),
        ("dresses", "dress"),
        ("watches", "watch"),
        ("boxes", "box"),
        ("lamps", "lamp"),
        ("shoes", "shoe"),
        ("glass", "glass"),
        ("bus", "bus"),
        ("gas", "gas"),
        ("tennis", "tennis"),
        ("ties", "tie"),
    ],
)
def test_plural(word: str, expected: str) -> None:
    assert breakdowns.plural(word) == expected


def test_content_words_ignore_case_stop_words_and_punctuation() -> None:
    assert breakdowns.content_words("The Lamps for a car-seat, 12v") == {"lamp", "car", "seat", "12v"}


def test_subsets() -> None:
    queries = [(1, "hats"), (2, "red hats for men"), (3, "to be"), (4, "lamp")]
    exact = {1: ["A"], 2: ["A", "B"], 3: ["A"], 4: []}
    titles = {"A": "Headwear", "B": "Hat, one size"}

    found = breakdowns.subsets(queries, exact, titles)

    assert found[breakdowns.SHORT] == {1, 3, 4}
    assert found[breakdowns.LONG] == {2}
    assert found[breakdowns.ONE] == {1, 3}
    assert found[breakdowns.FEW] == {2}
    assert found[breakdowns.MANY] == set()
    assert found[breakdowns.MISMATCH] == {1}
    assert found[breakdowns.SHARED] == {2}  # one Exact product with a shared word is enough
