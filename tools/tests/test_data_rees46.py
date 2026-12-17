"""`shop data fetch rees46` and `shop data profile rees46` on a synthetic REES46-format fixture (Task 7.1).

No network and no Kaggle credential: a fake runner plays the Kaggle CLI and writes the zip it would download.
"""

from __future__ import annotations

import io
import zipfile
from collections import namedtuple
from pathlib import Path

import pytest
from conftest import REPO_ROOT, FakeSystem

from shoptools.data import rees46
from shoptools.data.manifest import read_manifest
from shoptools.doctor.checks import DoctorContext
from shoptools.doctor.data_checks import check_data
from shoptools.doctor.expected import VERSIONS_FILE, load_expected
from shoptools.doctor.model import Status

HEADER = ",".join(rees46.COLUMNS)
# Synthetic rows in the REES46 format: 2 days, 3 sessions, 1 empty category_code, 1 empty brand.
HEATER = "3900821,2053013552326770905,appliances.environment.water_heater"
ROWS = [
    "2019-10-01 00:00:00 UTC,view,44600062,2103807459595387724,,shiseido,35.79,541312140,s-1",
    f"2019-10-01 00:00:01 UTC,view,{HEATER},aqua,33.20,554748717,s-1",
    f"2019-10-01 00:00:02 UTC,cart,{HEATER},aqua,33.20,554748717,s-2",
    f"2019-10-02 10:00:00 UTC,purchase,{HEATER},,33.20,554748717,s-2",
    "2019-10-02 11:00:00 UTC,remove_from_cart,17200506,2053013559792632471,"
    "furniture.living_room.sofa,rondell,543.10,519107250,s-3",
]
CSV = (HEADER + "\n" + "\n".join(ROWS) + "\n").encode()
Usage = namedtuple("Usage", "total used free")
NO_CREDENTIAL: dict[str, str] = {}
WITH_TOKEN = {"KAGGLE_API_TOKEN": "x"}


def quiet(text: str) -> None:
    pass


def zip_bytes(name: str, content: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
    return buffer.getvalue()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose pin expects the synthetic CSV's size; the real machine minimums; plenty of disk."""
    real = (REPO_ROOT / VERSIONS_FILE).read_text(encoding="utf-8")
    pin = (
        "[datasets.rees46]\n"
        'dataset = "owner/rees"\nversion = 8\nlicense = "test license"\nkaggle_cli = "9.9.9"\n'
        'default_months = ["oct"]\n\n'
        f'[[datasets.rees46.files]]\nmonth = "oct"\nname = "2019-Oct.csv"\ncsv_bytes = {len(CSV)}\n'
        "archive_bytes = 1000\n\n"
        '[[datasets.rees46.files]]\nmonth = "nov"\nname = "2019-Nov.csv"\ncsv_bytes = 9010000000\n'
        "archive_bytes = 2690000000\n"
    )
    path = tmp_path / VERSIONS_FILE
    path.parent.mkdir(parents=True)
    path.write_text(real[: real.index("[datasets.esci]")] + pin, encoding="utf-8")
    monkeypatch.setattr(rees46.shutil, "disk_usage", lambda _path: Usage(10**12, 0, 500 * 10**9))
    return tmp_path


def kaggle_runner(calls: list[list[str]], content: bytes = CSV, code: int = 0):
    """Plays `kaggle datasets download ... -f <name> -p <folder>`: writes <folder>/<name>.zip."""

    def runner(command: list[str]) -> int:
        calls.append(command)
        if code == 0:
            name = command[command.index("-f") + 1]
            folder = Path(command[command.index("-p") + 1])
            (folder / f"{name}.zip").write_bytes(zip_bytes(name, content))
        return code

    return runner


def fetch(root: Path, calls: list[list[str]], **kwargs) -> int:
    options = {
        "yes": True,
        "write": quiet,
        "environ": WITH_TOKEN,
        "home": root,
        "runner": kaggle_runner(calls),
    }
    options.update(kwargs)
    return rees46.run_fetch(root, **options)


def test_real_pin() -> None:
    pin = rees46.load_pin(REPO_ROOT)

    assert pin.dataset == "mkechinov/ecommerce-behavior-data-from-multi-category-store"
    assert pin.version == 8
    assert pin.default_months == ("oct",)
    assert [file.relative_path for file in pin.select(None)] == ["data/raw/rees46/2019-Oct.csv.zip"]
    assert pin.kaggle_command("x") == [
        "uvx",
        "--from",
        f"kaggle=={pin.kaggle_cli}",
        "--with",
        "six==1.17.0",
        "kaggle",
        "x",
    ]


def test_select_months_and_unknown_month(repo: Path) -> None:
    pin = rees46.load_pin(repo)

    assert [file.month for file in pin.select(rees46.parse_months("Nov, oct,nov"))] == ["nov", "oct"]
    with pytest.raises(rees46.Rees46Error, match="unknown month"):
        pin.select(["dec"])


def test_credential_presence_only(tmp_path: Path) -> None:
    assert rees46.credential_source({}, tmp_path) is None
    assert rees46.credential_source({"KAGGLE_API_TOKEN": "t"}, tmp_path).startswith("KAGGLE_API_TOKEN")
    (tmp_path / ".kaggle").mkdir()
    (tmp_path / ".kaggle" / "access_token").write_text("secret")
    source = rees46.credential_source({}, tmp_path)
    assert source.endswith("access_token")
    assert "secret" not in source


def test_dry_run_downloads_nothing(repo: Path) -> None:
    calls: list[list[str]] = []
    lines: list[str] = []

    assert fetch(repo, calls, dry_run=True, write=lines.append, environ=NO_CREDENTIAL) == 0
    assert calls == []
    assert "Kaggle credential: none found" in "".join(lines)
    assert not (repo / "data").exists()


def test_refuses_without_credential(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[list[str]] = []

    assert fetch(repo, calls, environ=NO_CREDENTIAL) == 1
    assert calls == []
    assert "Generate New Token" in capsys.readouterr().err


def test_refuses_when_the_disk_would_go_below_the_doctor_minimum(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(rees46.shutil, "disk_usage", lambda _path: Usage(10**12, 0, 21 * 10**9))
    calls: list[list[str]] = []

    assert fetch(repo, calls) == 1
    assert calls == []
    assert "not enough free disk" in capsys.readouterr().err


def test_asks_before_downloading(repo: Path) -> None:
    calls: list[list[str]] = []

    assert fetch(repo, calls, yes=False, ask=lambda prompt: "no") == 1
    assert calls == []


def test_fetch_verifies_records_and_skips_next_time(repo: Path) -> None:
    calls: list[list[str]] = []

    assert fetch(repo, calls) == 0
    assert calls[0][:4] == ["uvx", "--from", "kaggle==9.9.9", "kaggle"]
    assert calls[0][4:9] == ["datasets", "download", "owner/rees", "-f", "2019-Oct.csv"]
    archive = repo / "data" / "raw" / "rees46" / "2019-Oct.csv.zip"
    assert archive.is_file()
    assert not (repo / rees46.STAGING_DIR / "2019-Oct.csv.zip").exists()
    (entry,) = read_manifest(repo)
    assert entry.path == "data/raw/rees46/2019-Oct.csv.zip"
    assert entry.version == "owner/rees@8"
    assert entry.size_bytes == archive.stat().st_size
    assert entry.license == "test license"
    assert len(entry.sha256) == 64

    assert fetch(repo, calls) == 0
    assert len(calls) == 1  # recorded and present: not downloaded again


def test_fetch_reports_a_kaggle_error(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert fetch(repo, [], runner=kaggle_runner([], code=1)) == 1
    assert "403" in capsys.readouterr().err
    assert read_manifest(repo) == []


def test_fetch_refuses_an_archive_of_the_wrong_size(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert fetch(repo, [], runner=kaggle_runner([], content=CSV * 3)) == 1
    assert "another dataset version" in capsys.readouterr().err
    assert not (repo / "data" / "raw" / "rees46" / "2019-Oct.csv.zip").exists()


def test_fetch_refuses_a_corrupt_archive(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def runner(command: list[str]) -> int:
        folder = Path(command[command.index("-p") + 1])
        (folder / "2019-Oct.csv.zip").write_bytes(zip_bytes("2019-Oct.csv", CSV)[:-30])
        return 0

    assert fetch(repo, [], runner=runner) == 1
    assert "not a complete zip" in capsys.readouterr().err
    assert read_manifest(repo) == []


def test_profile_counts_aggregates_only(repo: Path) -> None:
    assert fetch(repo, []) == 0
    assert rees46.run_profile(repo, write=quiet) == 0
    text = (repo / rees46.PROFILE_FILE).read_text(encoding="utf-8")

    assert "- events: 5; first `2019-10-01 00:00:00 UTC`, last `2019-10-02 11:00:00 UTC`" in text
    assert "distinct sessions (`user_session`): 3; distinct products: 3" in text
    assert "distinct `category_id`: 3; distinct `category_code`: 2" in text
    assert "empty `category_code` (mapped to `category_id`, `04` §7): 1 (20.0%)" in text
    assert "empty `brand`: 1 (20.0%)" in text
    assert "| month | view | cart | remove_from_cart | purchase | total |" in text
    assert "| 2019-10 | 2 | 1 | 1 | 1 | 5 |" in text
    assert "| 2019-10-01 | 2 | 1 | 0 | 0 | 3 | 3 |" in text
    assert "| 2019-10-02 | 0 | 0 | 1 | 1 | 2 | 5 |" in text
    assert f"- CSV inside `2019-Oct.csv`: {len(CSV):,} bytes" in text
    assert "| `2019-Oct.csv` | 0 | 0 s | 0 (0.0%) |" in text
    for private in ("541312140", "s-1", "shiseido"):  # user_id, session, brand values: never in the profile
        assert private not in text


def test_profile_reports_rows_out_of_order(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rees46, "CSV_BLOCK_BYTES", 256)  # the step back also crosses a block boundary
    tie = ROWS[1].replace("00:00:01", "00:00:00")  # same time as the row before, same length
    shuffled = [ROWS[0], tie, ROWS[3], ROWS[2], ROWS[4]]  # ROWS[2] comes 1 day 10 h after its time
    content = (HEADER + "\n" + "\n".join(shuffled) + "\n").encode()
    assert fetch(repo, [], runner=kaggle_runner([], content=content)) == 0
    assert rees46.run_profile(repo, write=quiet) == 0
    text = (repo / rees46.PROFILE_FILE).read_text(encoding="utf-8")

    assert "| `2019-Oct.csv` | 1 | 122,398 s | 1 (20.0%) |" in text


def test_profile_reads_in_bounded_blocks(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rees46, "CSV_BLOCK_BYTES", 256)  # several blocks for 5 rows
    monkeypatch.setattr(rees46, "SESSION_COMPACT_EVERY", 2)  # the session hashes are compacted on the way
    assert fetch(repo, []) == 0
    assert rees46.run_profile(repo, write=quiet) == 0

    text = (repo / rees46.PROFILE_FILE).read_text(encoding="utf-8")
    assert "| 2019-10 | 2 | 1 | 1 | 1 | 5 |" in text
    assert "distinct sessions (`user_session`): 3;" in text


def test_profile_refuses_before_the_fetch_and_on_a_wrong_header(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert rees46.run_profile(repo, write=quiet) == 1
    assert "not fetched" in capsys.readouterr().err

    wrong = CSV.replace(b"user_session", b"session", 1)
    assert fetch(repo, [], runner=kaggle_runner([], content=wrong)) == 0
    assert rees46.run_profile(repo, write=quiet) == 1
    assert "unexpected CSV header" in capsys.readouterr().err


def rees46_results(root: Path) -> dict:
    context = DoctorContext(FakeSystem(), load_expected(REPO_ROOT / VERSIONS_FILE), root)
    return {result.name: result for result in check_data(context) if result.name.startswith("REES46")}


def test_doctor_warns_before_the_fetch_and_is_ok_after(repo: Path) -> None:
    before = rees46_results(repo)
    assert list(before) == ["REES46 2019-Oct.csv.zip"]  # November is optional: no row until fetched
    assert before["REES46 2019-Oct.csv.zip"].status is Status.WARN

    assert fetch(repo, []) == 0
    assert rees46_results(repo)["REES46 2019-Oct.csv.zip"].status is Status.OK


def test_doctor_warns_when_recorded_but_not_fetched_here(repo: Path) -> None:
    """A fresh clone (CI): the committed manifest lists the archive, the git-ignored file is absent."""
    assert fetch(repo, []) == 0
    (repo / "data" / "raw" / "rees46" / "2019-Oct.csv.zip").unlink()

    result = rees46_results(repo)["REES46 2019-Oct.csv.zip"]
    assert (result.status, result.found) == (Status.WARN, "not fetched")


def test_doctor_fails_on_a_changed_or_unrecorded_archive(repo: Path) -> None:
    assert fetch(repo, []) == 0
    archive = repo / "data" / "raw" / "rees46" / "2019-Oct.csv.zip"
    archive.write_bytes(archive.read_bytes() + b"x")
    assert rees46_results(repo)["REES46 2019-Oct.csv.zip"].status is Status.FAIL

    (repo / "data" / "manifest.toml").unlink()
    result = rees46_results(repo)["REES46 2019-Oct.csv.zip"]
    assert (result.status, result.found) == (Status.FAIL, "not in data/manifest.toml")


def test_cli_routes_rees46_and_refuses_months_for_esci(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from shoptools import cli

    seen: list[tuple] = []
    monkeypatch.setattr(cli, "_repo_root", lambda command: REPO_ROOT)
    monkeypatch.setattr(
        rees46,
        "run_fetch",
        lambda root, months, dry_run, yes: seen.append(("fetch", months, dry_run, yes)) or 0,
    )
    monkeypatch.setattr(rees46, "run_profile", lambda root, months: seen.append(("profile", months)) or 0)

    assert cli.main(["data", "fetch", "rees46", "--months", "oct,nov", "--dry-run"]) == 0
    assert cli.main(["data", "profile", "rees46"]) == 0
    assert seen == [("fetch", ["oct", "nov"], True, False), ("profile", None)]
    assert cli.main(["data", "fetch", "esci", "--months", "oct"]) == 2
    assert "rees46 only" in capsys.readouterr().err
