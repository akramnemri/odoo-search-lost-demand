"""`shop eval hide` (Task 8.0c): exactly the products of the set, exactly undone, never two sets at once."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from shoptools.eval import hidden
from shoptools.eval.hidden import DetectionEvalError, HideEnvironment, HideRecord
from shoptools.events import EsResponse

T0 = datetime(2027, 1, 2, 9, 0, 0, tzinfo=UTC)


class FakeShop:
    """Products by template ID, over JSON-2, and the index that follows them."""

    def __init__(self, products: dict[int, tuple[str, bool]]) -> None:
        self.codes = {template: code for template, (code, _) in products.items()}
        self.published = {template: published for template, (_, published) in products.items()}
        self.writes: list[tuple[list[int], bool]] = []
        self.fail_writes = False
        self.clock = T0

    def call(self, model: str, method: str, body: dict[str, Any]) -> Any:
        assert model == "product.template"
        if method == "search_read":
            [[name, operator, ids]] = body["domain"]
            assert (name, operator) == ("id", "in")
            return [
                {"id": i, "default_code": self.codes[i], "is_published": self.published[i]}
                for i in ids
                if i in self.codes
            ]
        assert method == "write"
        if self.fail_writes:
            raise hidden.odoodb.SetupError("refused")
        assert set(body["vals"]) == {"is_published"}
        self.writes.append((body["ids"], body["vals"]["is_published"]))
        self.published.update(dict.fromkeys(body["ids"], body["vals"]["is_published"]))
        return True

    def es(self, method: str, path: str, body: Any = None) -> EsResponse:
        assert (method, path) == ("POST", "/shop-products/_count")
        ids, published = (next(iter(c.values())) for c in body["query"]["bool"]["filter"])
        count = sum(self.published[i] == published["published"] for i in ids["template_id"])
        return EsResponse(200, {"count": count})

    def now(self) -> datetime:
        self.clock += timedelta(seconds=10)
        return self.clock

    def environment(self) -> HideEnvironment:
        return HideEnvironment(self.call, self.es, self.now)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    processed = tmp_path / "data" / "processed"
    processed.mkdir(parents=True)
    rows = {
        "hidden-dev": [{"query_id": 1, "product_id": p, "query_category": "x"} for p in ("P1", "P2", "P3")]
        + [{"query_id": 2, "product_id": "P1", "query_category": "x"}],
        "hidden-test": [{"query_id": 9, "product_id": "P4", "query_category": "x"}],
        "odoo_id_map": [{"product_id": f"P{n}", "template_id": n, "variant_id": n} for n in range(1, 6)],
    }
    for name, content in rows.items():
        pq.write_table(pa.Table.from_pylist(content), processed / f"{name}.parquet")
    outputs = {
        f"{name}.parquet": {
            "sha256": hashlib.sha256((processed / f"{name}.parquet").read_bytes()).hexdigest()
        }
        for name in ("hidden-dev", "hidden-test")
    }
    (processed / "slice-manifest.json").write_text(json.dumps({"outputs": outputs}), encoding="utf-8")
    return tmp_path


@pytest.fixture
def shop() -> FakeShop:
    return FakeShop({n: (f"P{n}", n != 3) for n in range(1, 6)})  # P3 was not published before


def test_hides_the_set_and_puts_back_only_what_it_changed(repo: Path, shop: FakeShop) -> None:
    path = hidden.apply_set(repo, "hidden-dev", shop.environment())
    assert shop.published == {1: False, 2: False, 3: False, 4: True, 5: True}
    record = json.loads(path.read_text(encoding="utf-8"))
    assert (record["template_ids"], record["already_unpublished"]) == ([1, 2], [3])
    assert record["started_at"] < record["applied_at"]

    [reverted] = hidden.revert(repo, shop.environment())
    assert shop.published == {1: True, 2: True, 3: False, 4: True, 5: True}
    assert reverted.reverted_at
    assert hidden.revert(repo, shop.environment()) == []  # a second revert changes nothing
    assert len(shop.writes) == 2


def test_an_interrupted_hide_can_be_reverted(repo: Path, shop: FakeShop) -> None:
    shop.fail_writes = True
    with pytest.raises(hidden.odoodb.SetupError):
        hidden.apply_set(repo, "hidden-dev", shop.environment())
    [(_, record)] = hidden.open_records(repo)
    assert (record.template_ids, record.applied_at) == ([1, 2], "")
    shop.fail_writes = False
    assert len(hidden.revert(repo, shop.environment())) == 1
    assert shop.published[1] and not shop.published[3]


def test_refuses_a_second_set(repo: Path, shop: FakeShop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hidden, "is_frozen", lambda _root: True)
    hidden.apply_set(repo, "hidden-dev", shop.environment())
    with pytest.raises(DetectionEvalError, match="hidden-dev is still hidden"):
        hidden.apply_set(repo, "hidden-test", shop.environment())
    assert shop.published[4]


def test_hidden_test_is_closed_before_the_freeze(repo: Path, shop: FakeShop) -> None:
    # tmp_path is no git repository, so there is no freeze tag
    with pytest.raises(DetectionEvalError, match="closed until the configuration freeze"):
        hidden.apply_set(repo, "hidden-test", shop.environment())
    assert shop.writes == []


def test_a_wrong_id_map_changes_nothing(repo: Path, shop: FakeShop) -> None:
    shop.codes[2] = "ANOTHER"
    with pytest.raises(DetectionEvalError, match="Nothing was changed"):
        hidden.apply_set(repo, "hidden-dev", shop.environment())
    assert shop.writes == [] and hidden.records(repo) == []


def test_a_changed_slice_file_is_refused(repo: Path, shop: FakeShop) -> None:
    (repo / "data" / "processed" / "hidden-dev.parquet").write_bytes(b"other")
    with pytest.raises(DetectionEvalError, match="do not match the slice manifest"):
        hidden.apply_set(repo, "hidden-dev", shop.environment())


def test_waits_for_the_index_then_gives_up() -> None:
    answers = iter([1, 2])
    ticks = iter(range(100))

    def es(_method: str, _path: str, _body: Any = None) -> EsResponse:
        return EsResponse(200, {"count": next(answers, 1)})

    def wait(ids: list[int]) -> None:
        hidden.wait_for_index(es, ids, False, timeout=5, clock=lambda: next(ticks), sleep=lambda _s: None)

    wait([1, 2])
    with pytest.raises(DetectionEvalError, match="1 of 2 products only"):
        wait([1, 2])


def test_what_was_hidden_during_a_run() -> None:
    def record(applied: str, reverting: str = "", reverted: str = "") -> HideRecord:
        return HideRecord("hidden-dev", [1], [], "2027-01-02T10:00:00Z", applied, reverting, reverted)

    applied = record("2027-01-02T10:01:00Z")
    run = ("2027-01-02T11:00:00Z", "2027-01-02T11:45:00Z")
    assert hidden.hidden_during([], *run) == "none"
    assert hidden.hidden_during([applied], *run) == "hidden-dev"
    before = record("2027-01-02T10:01:00Z", "2027-01-02T10:30:00Z", "2027-01-02T10:31:00Z")
    assert hidden.hidden_during([before], *run) == "none"
    assert hidden.hidden_during([applied], "2027-01-02T09:00:00Z", "2027-01-02T09:30:00Z") == "none"
    during = record("2027-01-02T10:01:00Z", "2027-01-02T11:30:00Z", "2027-01-02T11:31:00Z")
    for changed in (during, record("")):  # put back during the run; never completely hidden
        with pytest.raises(DetectionEvalError, match="cannot be scored"):
            hidden.hidden_during([changed], *run)


def test_run_hide_reports_errors(repo: Path, shop: FakeShop, capsys: pytest.CaptureFixture[str]) -> None:
    assert hidden.run_hide(repo, "hidden-dev", shop.environment()) == 0
    assert "2 products hidden" in capsys.readouterr().out
    assert hidden.run_hide(repo, "hidden-dev", shop.environment()) == 1
    assert "still hidden" in capsys.readouterr().err
    assert hidden.run_hide(repo, None, shop.environment()) == 0
    assert hidden.run_hide(repo, None, shop.environment()) == 0
    assert "Nothing is hidden" in capsys.readouterr().out
