"""`shop shoppers run` (Task 5.3): profiles, the WSL command, Locust's statistics and run.json, with fakes."""

from __future__ import annotations

import json
import shutil
import subprocess
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from shoptools import shoppers_run
from shoptools.shoppers_run import Profile, ShoppersRunError, WslSettings

REPO_ROOT = Path(__file__).resolve().parents[2]
WSL = WslSettings("Ubuntu", ".venvs/odoo-search-lost-demand")

# The header and rows of a real `locust_stats.csv` (Locust 2.47.0, 2026-12-15), numbers shortened.
STATS_CSV = (
    "Type,Name,Request Count,Failure Count,Median Response Time,Average Response Time,Min Response Time,"
    "Max Response Time,Average Content Size,Requests/s,Failures/s,50%,66%,75%,80%,90%,95%,98%,99%,99.9%,"
    "99.99%,100%\n"
    "GET,/shop/[product]?sid=[sid]&pos=[pos],18,0,130,146.2,72,476,38659.0,0.22,0.0,130,140,150,160,220,480,"
    "480,480,480,480,480\n"
    "POST,/shop/cart/add,4,1,140,150.5,76,485,900.0,0.05,0.01,140,140,160,170,230,490,490,490,490,490,490\n"
    "GET,/shop?search=[q],17,0,430,500.1,295,977,167476.0,0.21,0.0,430,540,580,600,940,980,980,980,980,980,"
    "980\n"
    ",Aggregated,39,1,300,318.0,72,977,103067.5,0.48,0.01,300,390,460,490,600,940,980,980,980,980,980\n"
)


def test_repository_profiles() -> None:
    profiles, wsl = shoppers_run.read_profiles(REPO_ROOT)
    assert wsl == WSL
    assert (profiles["smoke"].users, profiles["smoke"].run_time_s) == (5, 120)  # 05_ROADMAP Task 5.3
    assert (profiles["load"].users, profiles["load"].run_time_s) == (50, 600)
    assert profiles["detection"].placeholder and profiles["speed"].placeholder


def test_placeholder_and_unknown_profiles_are_refused() -> None:
    profiles, _ = shoppers_run.read_profiles(REPO_ROOT)
    with pytest.raises(ShoppersRunError, match="placeholder.*M8"):
        shoppers_run.choose_profile(profiles, "speed")
    with pytest.raises(ShoppersRunError, match="no profile 'fast'"):
        shoppers_run.choose_profile(profiles, "fast")


def _parsed() -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / shoppers_run.PROFILES_FILE).read_text(encoding="utf-8"))


def test_profile_values_must_be_positive() -> None:
    parsed = _parsed()
    parsed["profiles"]["smoke"]["users"] = 0
    with pytest.raises(ShoppersRunError, match="smoke"):
        shoppers_run.parse_profiles(parsed)


def test_environment_must_stay_in_the_home_folder() -> None:
    parsed = _parsed()
    parsed["wsl"]["environment"] = "../root/.venv"
    with pytest.raises(ShoppersRunError, match="home folder"):
        shoppers_run.parse_profiles(parsed)


def test_locust_command_passes_every_argument_without_a_shell() -> None:
    profile = Profile("smoke", "quick", users=5, spawn_rate=1, run_time_s=120)
    repo = "/mnt/c/Users/x/Lost Demand (ERP+ Big Data)/repo"
    command = shoppers_run.locust_command(WSL, profile, repo, f"{repo}/results/run-1", "run-1")
    assert command[:7] == ["wsl.exe", "-d", "Ubuntu", "--cd", repo, "--exec", "env"]
    assert "LOST_DEMAND_RUN_ID=run-1" in command
    # The environment path is $0 of `sh -c`: only $HOME is expanded, nothing else is parsed by a shell.
    start = command.index("sh")
    assert command[start : start + 4] == ["sh", "-c", 'exec "$HOME/$0/bin/locust" "$@"', WSL.environment]
    joined = " ".join(command)
    for expected in (
        "--headless",
        "--users 5",
        "--spawn-rate 1",
        "--run-time 120s",
        "--exit-code-on-error 1",
    ):
        assert expected in joined
    assert f"{repo}/results/run-1/locust" in command  # one argument, spaces included
    assert "-f" in command and command[command.index("-f") + 1] == "loadtest/locustfile.py"


def _completed(
    args: list[str], code: int = 0, out: str = "", err: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args, code, out, err)


def test_wsl_path_converts_and_reports_errors() -> None:
    ok = shoppers_run.wsl_path(WSL, Path("C:/x y"), lambda args, **_: _completed(args, out="/mnt/c/x y\n"))
    assert ok == "/mnt/c/x y"
    with pytest.raises(ShoppersRunError, match="wsl -l -v"):
        shoppers_run.wsl_path(WSL, Path("C:/x"), lambda args, **_: _completed(args, 1, err="no distro"))


def test_wsl_path_keeps_a_path_that_is_already_a_wsl_path() -> None:
    # Run from a WSL terminal (supervisor's manual test, 2026-12-16): wslpath would double the /mnt/c prefix.
    calls: list[list[str]] = []
    kept = shoppers_run.wsl_path(
        WSL, Path("/mnt/c/Users/x/repo"), lambda args, **_: calls.append(args) or _completed(args)
    )
    assert kept == "/mnt/c/Users/x/repo"
    assert calls == []


def test_locust_version_or_a_clear_message() -> None:
    found = lambda args, **_: _completed(args, out="locust 2.47.0 from /home/u/.venvs/x (Python 3.12.15)\n")  # noqa: E731
    assert shoppers_run.locust_version(WSL, found) == "2.47.0"
    with pytest.raises(ShoppersRunError, match="uv sync --group load"):
        shoppers_run.locust_version(WSL, lambda args, **_: _completed(args, 127, err="not found"))


def test_read_stats_and_summary_order(tmp_path: Path) -> None:
    path = tmp_path / "locust_stats.csv"
    path.write_text(STATS_CSV, encoding="utf-8")
    rows = shoppers_run.read_stats(path)
    assert [row.name for row in shoppers_run.ordered(rows)] == [
        "/shop?search=[q]",
        "/shop/[product]?sid=[sid]&pos=[pos]",
        "/shop/cart/add",
        "Aggregated",
    ]
    search = next(row for row in rows if row.name == "/shop?search=[q]")
    assert (search.requests, search.failures, search.median_ms, search.p95_ms) == (17, 0, 430, 980)
    cart = next(row for row in rows if row.name == "/shop/cart/add")
    assert cart.failure_rate == pytest.approx(0.25)
    text = shoppers_run.render_summary("run-1", Profile("smoke", "q", 5, 1, 120), rows)
    assert text.splitlines()[2].startswith("/shop?search=[q]")
    assert "25.0%" in text


def test_read_stats_reports_a_broken_file(tmp_path: Path) -> None:
    path = tmp_path / "locust_stats.csv"
    path.write_text("Type,Name\nGET,/x\n", encoding="utf-8")
    with pytest.raises(ShoppersRunError, match="statistics"):
        shoppers_run.read_stats(path)


def _repo(tmp_path: Path) -> Path:
    for name in (
        shoppers_run.PROFILES_FILE,
        shoppers_run.LOCUSTFILE,
        Path("loadtest") / "shopper_model.toml",
    ):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    shutil.copy(REPO_ROOT / "compose.yaml", tmp_path / "compose.yaml")
    return tmp_path


class FakeWsl:
    """Answers wslpath and --version, and plays Locust by writing its statistics into the run folder."""

    def __init__(self, repo: Path, stats: str, exit_code: int = 0) -> None:
        self.repo, self.stats, self.exit_code = repo, stats, exit_code
        self.commands: list[list[str]] = []

    def __call__(self, args: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(args)
        if "wslpath" in args:
            return _completed(args, out="/mnt/c/repo/" + Path(args[-1]).name + "\n")
        if "--version" in args:
            return _completed(args, out="locust 2.47.0 from x\n")
        folder = next((self.repo / "results").iterdir())
        if self.stats:
            (folder / "locust_stats.csv").write_text(self.stats, encoding="utf-8")
        return _completed(args, self.exit_code)


def _environment(fake: FakeWsl, shop_up: bool = True) -> shoppers_run.Environment:
    clock = iter([datetime(2026, 12, 15, 22, 0, tzinfo=UTC), datetime(2026, 12, 15, 22, 2, 5, tzinfo=UTC)])
    return shoppers_run.Environment(
        run=fake,
        shop_answers=lambda: shop_up,
        elasticsearch_version=lambda _: "9.5.5",
        now=lambda: next(clock),
    )


def test_run_writes_run_json_and_fails_on_failed_requests(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    fake = FakeWsl(repo, STATS_CSV)
    assert shoppers_run.run_shoppers(repo, "smoke", _environment(fake)) == 1  # one failed cart add
    folder = repo / "results" / "shoppers-smoke-20261215T220000Z"
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    assert meta["run_id"] == "shoppers-smoke-20261215T220000Z"
    assert meta["kind"] == "shoppers"
    assert meta["command"] == "uv run shop shoppers run --profile smoke"
    assert meta["config"]["profile"]["users"] == 5
    assert meta["seed"] == 20261025
    assert meta["versions"]["locust"] == "2.47.0" and meta["versions"]["elasticsearch"] == "9.5.5"
    assert meta["seconds"] == timedelta(minutes=2, seconds=5).total_seconds()
    assert meta["results"][0]["name"] == "/shop?search=[q]"
    run_command = fake.commands[-1]
    run_variable = "LOST_DEMAND_RUN_ID=shoppers-smoke-20261215T220000Z"  # pragma: allowlist secret (a run ID)
    assert run_variable in run_command
    assert "1 failed requests" in capsys.readouterr().err


def test_run_succeeds_without_failures(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _repo(tmp_path)
    clean = STATS_CSV.replace("POST,/shop/cart/add,4,1,", "POST,/shop/cart/add,4,0,").replace(
        ",Aggregated,39,1,", ",Aggregated,39,0,"
    )
    assert shoppers_run.run_shoppers(repo, "smoke", _environment(FakeWsl(repo, clean))) == 0
    out = capsys.readouterr().out
    assert "informal reading" in out and "Run folder: results/shoppers-smoke-" in out


def test_run_stops_early_when_the_shop_is_down(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _repo(tmp_path)
    fake = FakeWsl(repo, STATS_CSV)
    assert shoppers_run.run_shoppers(repo, "smoke", _environment(fake, shop_up=False)) == 1
    assert fake.commands == [] and not (repo / "results").exists()
    assert "is the stack up" in capsys.readouterr().err


def test_run_without_statistics_points_to_the_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _repo(tmp_path)
    assert shoppers_run.run_shoppers(repo, "smoke", _environment(FakeWsl(repo, "", exit_code=1))) == 1
    assert "locust.log" in capsys.readouterr().err
    assert (next((repo / "results").iterdir()) / "run.json").is_file()  # a failed run is still recorded
