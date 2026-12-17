"""REES46 reader and mapping (Task 7.2) on a synthetic REES46-format fixture; no network, no Elasticsearch.

`tools/tests/test_events_es.py` sends the same mapped events to a throwaway stream
(`uv run shop test events`).
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import REPO_ROOT
from test_data_rees46 import fetch, kaggle_runner, quiet
from test_data_rees46 import repo as repo  # noqa: F401 (the fixture: a repository with the pin, fetched by tests)

from shoptools import cli
from shoptools.data import rees46, rees46_reader
from shoptools.data.rees46_reader import ReadStats, iter_events

SECRET = "test-secret"  # pragma: allowlist secret (a test value, not a secret)
MEMBER = "2019-Oct.csv"
HEADER = ",".join(rees46.COLUMNS)
# 3 days; every type; one unknown type; empty category_code and brand; sessions s-1 to s-3.
HEATER = "3900821,2053013552326770905,appliances.water_heater"
ROWS = [
    "2019-10-01 00:00:00 UTC,view,44600062,2103807459595387724,,shiseido,35.79,541312140,s-1",
    f"2019-10-01 00:00:00 UTC,view,{HEATER},,33.20,554748717,s-1",
    f"2019-10-01 23:59:59 UTC,cart,{HEATER},aqua,33.20,554748717,s-2",
    f"2019-10-02 00:00:00 UTC,remove_from_cart,{HEATER},aqua,33.20,1,s-2",
    f"2019-10-02 10:00:00 UTC,purchase,{HEATER},aqua,33.20,1,s-2",
    f"2019-10-02 10:00:01 UTC,wishlist,{HEATER},aqua,33.20,1,s-2",
    "2019-10-03 08:00:00 UTC,view,17200506,2053013559792632471,furniture.sofa,rondell,543.10,519107250,s-3",
]


def csv_bytes(rows: list[str]) -> bytes:
    return (HEADER + "\n" + "\n".join(rows) + "\n").encode()


def archive_of(tmp_path: Path, rows: list[str], name: str = "a.zip") -> Path:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MEMBER, csv_bytes(rows))
    path = tmp_path / name
    path.write_bytes(buffer.getvalue())
    return path


def read(path: Path, **options) -> list[rees46_reader.ReplayRow]:
    options = {"run_id": "run-1", "secret": SECRET, **options}
    return list(iter_events(path, MEMBER, **options))


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def expected_session(value: str) -> str:
    return hmac.new(SECRET.encode(), value.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    return archive_of(tmp_path, ROWS)


def test_maps_every_type_as_04_section_7(archive: Path) -> None:
    rows = read(archive)
    by_row = {item.row: item.event for item in rows}

    assert [item.row for item in rows] == [1, 2, 3, 4, 5, 7]  # row 6 (wishlist) skipped
    assert by_row[1] == {
        "@timestamp": "2019-10-01T00:00:00.000Z",
        "event": {"id": rees46_reader.event_id(MEMBER, 1), "type": "product_view"},
        "source": "rees46",
        "traffic": "replay",
        "labels": {"run_id": "run-1"},
        "session": {"id": expected_session("s-1")},
        "product": {"id": "44600062", "category": "2103807459595387724", "brand": "shiseido", "price": 35.79},
    }
    assert by_row[3]["event"]["type"] == "add_to_cart"
    assert by_row[3]["cart"] == {"quantity": 1}
    assert by_row[4]["event"]["type"] == "remove_from_cart"
    assert by_row[4]["cart"] == {"quantity": 1}
    assert by_row[5]["event"]["type"] == "purchase"
    assert by_row[5]["order"] == {"id": "rees46-" + expected_session("s-2")[:16], "line_amount": 33.2}
    assert "cart" not in by_row[5] and "order" not in by_row[3] and "order" not in by_row[1]


def test_empty_category_code_and_brand(archive: Path) -> None:
    by_row = {item.row: item.event for item in read(archive)}

    assert by_row[1]["product"]["category"] == "2103807459595387724"  # category_id
    assert by_row[2]["product"]["category"] == "appliances.water_heater"
    assert "brand" not in by_row[2]["product"]


def test_never_carries_user_id_or_the_raw_session(archive: Path) -> None:
    text = json.dumps([item.event for item in read(archive)])

    for private in ("541312140", "554748717", "519107250", '"s-1"', '"s-2"'):
        assert private not in text


def test_hashes_are_deterministic_and_keyed(tmp_path: Path, archive: Path) -> None:
    first = read(archive)
    again = read(archive)
    other_key = read(archive, secret="another")
    other_file = archive_of(tmp_path, ROWS, "b.zip")

    assert [i.event for i in first] == [i.event for i in again]
    assert first[0].event["session"] == first[1].event["session"]  # same session, same hash
    assert first[0].event["session"] != other_key[0].event["session"]
    assert [i.event["event"]["id"] for i in first] == [i.event["event"]["id"] for i in other_key]  # key-free
    assert len({i.event["event"]["id"] for i in first}) == len(first)
    assert rees46_reader.event_id(MEMBER, 1) != rees46_reader.event_id("2019-Nov.csv", 1)
    assert [i.event for i in read(other_file)] == [i.event for i in first]  # the member name makes the ID


def test_date_range_and_early_stop(archive: Path) -> None:
    stats = ReadStats()
    rows = read(archive, start=utc(2019, 10, 1, 23, 59, 59), end=utc(2019, 10, 2, 10), stats=stats)

    assert [item.row for item in rows] == [3, 4]
    assert rows[0].event_time == utc(2019, 10, 1, 23, 59, 59)
    assert stats.reached_end
    assert (stats.rows_read, stats.skipped_before, stats.events) == (4, 2, 2)


def test_bare_dates_cover_whole_days(archive: Path) -> None:
    start = rees46_reader.parse_bound("2019-10-02", is_end=False)
    end = rees46_reader.parse_bound("2019-10-02", is_end=True)

    assert (start, end) == (utc(2019, 10, 2), utc(2019, 10, 3))
    assert [item.row for item in read(archive, start=start, end=end)] == [4, 5]
    assert rees46_reader.parse_bound("2019-10-02T10:00", is_end=True) == utc(2019, 10, 2, 10)
    with pytest.raises(rees46.Rees46Error, match="not a date"):
        rees46_reader.parse_bound("yesterday", is_end=False)


def test_resume_after_a_row_without_gaps_or_duplicates(archive: Path) -> None:
    everything = [item.row for item in read(archive)]
    first = [item.row for item in read(archive, end=utc(2019, 10, 2))]
    rest = [item.row for item in read(archive, start_row=first[-1])]

    assert first + rest == everything


def test_unknown_types_are_counted_not_sent(archive: Path) -> None:
    stats = ReadStats()
    read(archive, stats=stats)

    assert stats.unknown_types == {"wishlist": 1}
    assert stats.events == 6
    assert stats.rows_read == 7


def test_refuses_an_unsorted_file(tmp_path: Path) -> None:
    shuffled = archive_of(tmp_path, [ROWS[0], ROWS[4], ROWS[2]])

    with pytest.raises(rees46.Rees46Error, match="row 3 is earlier"):
        read(shuffled)


def test_refuses_an_empty_secret(archive: Path) -> None:
    with pytest.raises(rees46.Rees46Error, match="EVENT_HASH_SECRET"):
        read(archive, secret="")


def test_small_blocks_give_the_same_events(archive: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    expected = [(i.row, i.event) for i in read(archive)]
    monkeypatch.setattr(rees46, "CSV_BLOCK_BYTES", 256)  # several blocks: bounded memory, same output

    stats = ReadStats()
    assert [(i.row, i.event) for i in read(archive, stats=stats)] == expected
    assert [i.row for i in read(archive, start=utc(2019, 10, 2), end=utc(2019, 10, 3))] == [4, 5]
    assert [i.row for i in read(archive, start_row=4)] == [5, 7]
    with pytest.raises(rees46.Rees46Error, match="row 3 is earlier"):
        read(archive_of(archive.parent, [ROWS[0], ROWS[4], ROWS[2]], "c.zip"))


def test_reading_stays_lazy(archive: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rees46, "CSV_BLOCK_BYTES", 256)
    stats = ReadStats()
    first = next(iter_events(archive, MEMBER, run_id="r", secret=SECRET, stats=stats))

    assert first.row == 1
    assert stats.rows_read < len(ROWS)  # only the first block was parsed


# --- `shop data preview rees46` ----------------------------------------------------------------------------


@pytest.fixture
def wide_size_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pin of `repo` expects the 7.1 fixture's CSV size; these rows are another size."""
    monkeypatch.setattr(rees46, "SIZE_TOLERANCE", 10.0)


@pytest.fixture
def fetched(repo: Path, wide_size_check: None) -> Path:  # noqa: F811
    """The test repository with the fixture fetched as 2019-Oct.csv.zip and an .env holding the secret."""
    assert fetch(repo, [], runner=kaggle_runner([], content=csv_bytes(ROWS))) == 0
    (repo / ".env").write_text(f"EVENT_HASH_SECRET={SECRET}\n", encoding="utf-8")
    return repo


def test_preview_prints_mapped_events(fetched: Path) -> None:
    lines: list[str] = []

    assert rees46_reader.run_preview(fetched, start_text="2019-10-02", limit=2, write=lines.append) == 0
    shown = [json.loads(line) for line in lines[:-1]]
    assert [item["row"] for item in shown] == [4, 5]
    assert shown[0]["event"]["labels"] == {"run_id": "preview"}
    assert shown[0]["event"]["session"]["id"] == expected_session("s-2")
    assert lines[-1].startswith("Shown: 2 events")


def test_preview_counts_a_range(fetched: Path) -> None:
    lines: list[str] = []

    assert (
        rees46_reader.run_preview(
            fetched, start_text="2019-10-01", end_text="2019-10-02", count=True, write=lines.append
        )
        == 0
    )
    assert len(lines) == 1
    assert lines[0].startswith(
        "Counted: 5 events; rows read 6 (skipped before the range 0; unknown types: wishlist 1)"
    )


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"limit": 21}, "--limit"),
        ({"start_text": "2019-10-03", "end_text": "2019-10-02"}, "before --from"),
        ({"start_text": "soon"}, "not a date"),
    ],
)
def test_preview_refuses_bad_arguments(
    fetched: Path, capsys: pytest.CaptureFixture[str], options: dict, message: str
) -> None:
    assert rees46_reader.run_preview(fetched, write=quiet, **options) == 1
    assert message in capsys.readouterr().err


def test_preview_needs_the_archive_and_the_secret(
    repo: Path,  # noqa: F811
    wide_size_check: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert rees46_reader.run_preview(repo, write=quiet) == 1
    assert "not fetched" in capsys.readouterr().err

    assert fetch(repo, [], runner=kaggle_runner([], content=csv_bytes(ROWS))) == 0
    assert rees46_reader.run_preview(repo, write=quiet) == 1
    assert "EVENT_HASH_SECRET" in capsys.readouterr().err


def test_cli_routes_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple] = []
    monkeypatch.setattr(cli, "_repo_root", lambda command: REPO_ROOT)
    monkeypatch.setattr(
        rees46_reader, "run_preview", lambda *args, **kwargs: seen.append((args[1:], kwargs)) or 0
    )

    assert (
        cli.main(["data", "preview", "rees46", "--from", "2019-10-01", "--to", "2019-10-02", "--count"]) == 0
    )
    assert seen == [((None, "2019-10-01", "2019-10-02"), {"limit": 3, "count": True})]
