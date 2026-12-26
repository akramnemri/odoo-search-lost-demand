"""Subsets of a query set for the NDCG breakdowns (protocol §6.4), as pure functions.

- Query length: words of the normalized query, 1-2 or 3 and more.
- Number of Exact products judged for the query: 1, 2-5, 6 and more.
- Vocabulary mismatch: no Exact product's title shares a content word with the query. A content word is a run
  of letters or digits of the normalized text, without the stop words, with a simple plural folding.

Two details the protocol leaves open are fixed here before the test set is opened: the stop words are the 33
of Lucene's `_english_` list (the one Elasticsearch uses), and the plural folding is `plural` below. A query
whose words are all stop words has no content word: it is left out of the vocabulary subsets.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

from shoptools.data.normalize import normalize_query

INDICATIVE_BELOW = 30  # protocol §6.4: smaller subsets are indicative only
STOP_WORDS = frozenset(
    """
    a an and are as at be but by for if in into is it no not of on or such
    that the their then there these they this to was will with
    """.split()  # noqa: SIM905 - easier to compare with Lucene's list
)
_WORD = re.compile(r"[^\W_]+")

SHORT, LONG = "1-2 words", "3+ words"
ONE, FEW, MANY = "1 Exact product", "2-5 Exact products", "6+ Exact products"
MISMATCH, SHARED = "vocabulary mismatch", "a shared content word"
SUBSETS = (SHORT, LONG, ONE, FEW, MANY, MISMATCH, SHARED)


def plural(word: str) -> str:
    """`batteries` -> `battery`, `dresses` -> `dress`, `lamps` -> `lamp`; `glass`, `bus` and `gas` stay."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "shes", "ches", "xes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def content_words(text: str) -> set[str]:
    return {plural(word) for word in _WORD.findall(normalize_query(text)) if word not in STOP_WORDS}


def _size(count: int) -> str:
    if count == 1:
        return ONE
    return FEW if count <= 5 else MANY


def subsets(
    queries: Sequence[tuple[int, str]], exact: Mapping[int, Iterable[str]], titles: Mapping[str, str]
) -> dict[str, set[int]]:
    """Query ids per subset. `exact`: query id -> its Exact products; `titles`: product id -> title."""
    found: dict[str, set[int]] = {name: set() for name in SUBSETS}
    for query_id, text in queries:
        found[SHORT if len(normalize_query(text).split()) <= 2 else LONG].add(query_id)
        products = list(exact.get(query_id, ()))
        if not products:
            continue
        found[_size(len(products))].add(query_id)
        words = content_words(text)
        if words:
            shared = any(words & content_words(titles[product]) for product in products)
            found[SHARED if shared else MISMATCH].add(query_id)
    return found
