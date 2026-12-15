"""`shop shoppers run --profile <name>`: a headless Locust run of the virtual shoppers (Task 5.3, FR11).

Locust runs in WSL (supervisor's choice, 2026-12-15; loadtest/README.md); this command runs on Windows like
the other tools and starts it through `wsl.exe`. The arguments go one by one with `--exec` (no shell between,
so the spaces of the repository path stay intact); Windows paths become WSL paths with `wslpath -a`.

Profiles: `loadtest/profiles.toml` (smoke, load; detection and speed are placeholders until M8).

Outputs (git-ignored): `results/shoppers-<profile>-<UTC time>/` with Locust's `locust_stats.csv`,
`locust_stats_history.csv`, `locust_failures.csv`, `locust_exceptions.csv`, `report.html`, `stats.json`,
`locust.log`, and `run.json` (docs/ai/04_DATA_SEARCH_EVALUATION.md §12). The run ID goes to the shop in the
`X-Lost-Demand-Run` header, so the events of the run carry it in `labels.run_id`.

The printed summary is an informal reading (M5): the reported speed measurement is E3, in M8.
"""

from __future__ import annotations

import csv
import hashlib
import json
import platform
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import events, shoppers, snapshot, stack
from shoptools.eval import ndcg

PROFILES_FILE = Path("loadtest") / "profiles.toml"
LOCUSTFILE = Path("loadtest") / "locustfile.py"
DATA_FILES = ("queries-dev.parquet", "queries-test.parquet", "qrels.parquet", "odoo_id_map.parquet")
SEARCH_ROW = "/shop?search=[q]"
AGGREGATED = "Aggregated"
# After the run time Locust lets each running visit finish, up to this long: a visit with a checkout has
# up to about 10 think times of 2-8 s; a visit stopped mid-checkout leaves a payment without its confirmation.
STOP_TIMEOUT_S = 90
WSL_TIMEOUT_S = 60  # for the short WSL calls (wslpath, --version)

Runner = Callable[..., subprocess.CompletedProcess[str]]


class ShoppersRunError(Exception):
    pass


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    users: int = 0
    spawn_rate: float = 0.0
    run_time_s: int = 0
    placeholder: str = ""  # the milestone that defines it; a placeholder cannot run


@dataclass(frozen=True)
class WslSettings:
    distro: str
    environment: str  # relative to the Linux home folder


@dataclass(frozen=True)
class StatsRow:
    method: str
    name: str
    requests: int
    failures: int
    median_ms: float
    p95_ms: float
    average_ms: float
    requests_per_s: float

    @property
    def failure_rate(self) -> float:
        return self.failures / self.requests if self.requests else 0.0


def parse_profiles(parsed: Mapping[str, Any]) -> tuple[dict[str, Profile], WslSettings]:
    try:
        wsl = WslSettings(str(parsed["wsl"]["distro"]), str(parsed["wsl"]["environment"]).strip("/"))
        profiles: dict[str, Profile] = {}
        for name, values in parsed["profiles"].items():
            if "placeholder" in values:
                profiles[name] = Profile(
                    name, str(values["description"]), placeholder=str(values["placeholder"])
                )
                continue
            profile = Profile(
                name,
                str(values["description"]),
                users=int(values["users"]),
                spawn_rate=float(values["spawn_rate"]),
                run_time_s=int(values["run_time_s"]),
            )
            if profile.users < 1 or profile.spawn_rate <= 0 or profile.run_time_s < 1:
                raise ShoppersRunError(f"profile {name}: users, spawn_rate and run_time_s must be positive")
            profiles[name] = profile
    except KeyError as error:
        raise ShoppersRunError(f"{PROFILES_FILE}: missing setting {error}") from error
    if not wsl.distro or not wsl.environment or ".." in wsl.environment.split("/"):
        raise ShoppersRunError(
            f"{PROFILES_FILE}: [wsl] needs a distro and an environment inside the home folder"
        )
    return profiles, wsl


def read_profiles(repo_root: Path) -> tuple[dict[str, Profile], WslSettings]:
    with (repo_root / PROFILES_FILE).open("rb") as handle:
        return parse_profiles(tomllib.load(handle))


def choose_profile(profiles: Mapping[str, Profile], name: str) -> Profile:
    profile = profiles.get(name)
    if profile is None:
        raise ShoppersRunError(f"no profile {name!r}; profiles: {', '.join(sorted(profiles))}")
    if profile.placeholder:
        raise ShoppersRunError(f"profile {name!r} is a placeholder: it is defined in {profile.placeholder}")
    return profile


def _wsl(wsl: WslSettings, *args: str) -> list[str]:
    return ["wsl.exe", "-d", wsl.distro, "--exec", *args]


def _locust_in_environment(wsl: WslSettings) -> list[str]:
    # `sh -c` only expands $HOME; the environment path ($0) and Locust's arguments ($@) pass untouched.
    return ["sh", "-c", 'exec "$HOME/$0/bin/locust" "$@"', wsl.environment]


def wsl_path(wsl: WslSettings, path: Path, run: Runner = subprocess.run) -> str:
    """The WSL path of a folder. Run from a WSL terminal, the path is already one: `wslpath -a` would
    prefix it again (`/mnt/c/mnt/c/...`), so it is kept as it is."""
    if path.as_posix().startswith("/"):
        return path.as_posix()
    result = run(
        _wsl(wsl, "wslpath", "-a", str(path)),
        capture_output=True,
        text=True,
        timeout=WSL_TIMEOUT_S,
        check=False,
    )
    converted = result.stdout.strip()
    if result.returncode != 0 or not converted.startswith("/"):
        raise ShoppersRunError(
            f"wslpath failed in WSL distro {wsl.distro!r} (is it installed? `wsl -l -v`): "
            f"{result.stderr.strip()}"
        )
    return converted


def locust_version(wsl: WslSettings, run: Runner = subprocess.run) -> str:
    result = run(
        _wsl(wsl, *_locust_in_environment(wsl), "--version"),
        capture_output=True,
        text=True,
        timeout=WSL_TIMEOUT_S,
        check=False,
    )
    words = result.stdout.split()
    if result.returncode != 0 or len(words) < 2 or words[0] != "locust":
        raise ShoppersRunError(
            f"Locust is not installed in WSL (~/{wsl.environment}): "
            "follow loadtest/README.md, `uv sync --group load`"
        )
    return words[1]


def locust_command(
    wsl: WslSettings, profile: Profile, repo_wsl: str, folder_wsl: str, run_id: str
) -> list[str]:
    """The `wsl.exe` command line of a headless run (no shell: each argument is passed as it is)."""
    return [
        "wsl.exe",
        "-d",
        wsl.distro,
        "--cd",
        repo_wsl,
        "--exec",
        "env",
        f"LOST_DEMAND_RUN_ID={run_id}",
        *_locust_in_environment(wsl),
        "-f",
        LOCUSTFILE.as_posix(),
        "--headless",
        "--users",
        str(profile.users),
        "--spawn-rate",
        f"{profile.spawn_rate:g}",
        "--run-time",
        f"{profile.run_time_s}s",
        "--stop-timeout",
        str(STOP_TIMEOUT_S),
        "--only-summary",
        "--csv",
        f"{folder_wsl}/locust",
        "--html",
        f"{folder_wsl}/report.html",
        "--json-file",
        f"{folder_wsl}/stats",
        "--logfile",
        f"{folder_wsl}/locust.log",
        "--exit-code-on-error",
        "1",
    ]


def read_stats(path: Path) -> list[StatsRow]:
    """Locust's `<prefix>_stats.csv`: one row per request name, then the `Aggregated` row."""
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            return [
                StatsRow(
                    method=row["Type"],
                    name=row["Name"],
                    requests=int(row["Request Count"]),
                    failures=int(row["Failure Count"]),
                    median_ms=float(row["50%"]),
                    p95_ms=float(row["95%"]),
                    average_ms=float(row["Average Response Time"]),
                    requests_per_s=float(row["Requests/s"]),
                )
                for row in csv.DictReader(handle)
            ]
    except (OSError, KeyError, ValueError) as error:
        raise ShoppersRunError(f"cannot read Locust's statistics {path}: {error}") from error


def ordered(rows: Sequence[StatsRow]) -> list[StatsRow]:
    """The search page first, the other requests by name, the aggregate last."""
    return sorted(rows, key=lambda row: (row.name == AGGREGATED, row.name != SEARCH_ROW, row.name))


def render_summary(run_id: str, profile: Profile, rows: Sequence[StatsRow]) -> str:
    lines = [
        f"{run_id}: {profile.users} shoppers, {profile.run_time_s} s "
        "(informal reading; E3 is measured in M8)",
        f"{'request':<46} {'count':>7} {'errors':>8} {'p50 ms':>8} {'p95 ms':>8}",
    ]
    for row in ordered(rows):
        lines.append(
            f"{row.name[:46]:<46} {row.requests:>7} {row.failure_rate:>7.1%} "
            f"{row.median_ms:>8.0f} {row.p95_ms:>8.0f}"
        )
    return "\n".join(lines) + "\n"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _elasticsearch_version(repo_root: Path) -> str:
    try:
        call = events.es_caller("shop_tools", events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"))
        return str(call("GET", "/").body["version"]["number"])
    except Exception:  # noqa: BLE001 - metadata only: a missing version never stops a run
        return ""


def _shop_answers(url: str = stack.ODOO_URL) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/web/login", timeout=10) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


@dataclass
class Environment:
    """What a run talks to; tests replace it with fakes."""

    run: Runner = subprocess.run
    shop_answers: Callable[[], bool] = _shop_answers
    elasticsearch_version: Callable[[Path], str] = _elasticsearch_version
    now: Callable[[], datetime] = lambda: datetime.now(UTC)


def run_shoppers(repo_root: Path, profile_name: str, env: Environment | None = None) -> int:
    env = env or Environment()
    try:
        profiles, wsl = read_profiles(repo_root)
        profile = choose_profile(profiles, profile_name)
        model = shoppers.read_model(repo_root)
        if not env.shop_answers():
            raise ShoppersRunError(
                f"the shop does not answer at {stack.ODOO_URL}: is the stack up? `uv run shop status`"
            )
        version = locust_version(wsl, env.run)
        started_at = env.now()
        run_id = f"shoppers-{profile.name}-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
        folder = repo_root / "results" / run_id
        folder.mkdir(parents=True, exist_ok=False)
        command = locust_command(
            wsl, profile, wsl_path(wsl, repo_root, env.run), wsl_path(wsl, folder, env.run), run_id
        )
    except ShoppersRunError as error:
        print(f"shop shoppers run: {error}", file=sys.stderr)
        return 1

    print(
        f"{run_id}: Locust in WSL ({wsl.distro}), {profile.users} shoppers for {profile.run_time_s} s ...",
        flush=True,
    )
    # No timeout: Locust stops itself after the run time and the stop timeout.
    exit_code = env.run(command, check=False).returncode
    ended_at = env.now()
    stats_file = folder / "locust_stats.csv"
    rows = read_stats(stats_file) if stats_file.is_file() else []
    git = snapshot.git_sha(repo_root)
    processed = repo_root / shoppers.PROCESSED
    meta = {
        "run_id": run_id,
        "kind": "shoppers",
        "git_sha": git.removesuffix("-dirty"),
        "git_dirty": git.endswith("-dirty"),
        "command": f"uv run shop shoppers run --profile {profile.name}",
        "config": {
            "profile": asdict(profile),
            "wsl": asdict(wsl),
            "shopper_model": asdict(model),
            "shopper_model_sha256": _sha256(repo_root / shoppers.MODEL_FILE),
            "profiles_sha256": _sha256(repo_root / PROFILES_FILE),
            "locustfile_sha256": _sha256(repo_root / LOCUSTFILE),
        },
        "seed": model.seed,
        "versions": {
            "odoo_image": ndcg._odoo_image(repo_root),
            "elasticsearch": env.elasticsearch_version(repo_root),
            "locust": version,
            "python": platform.python_version(),
        },
        "data": {name: _sha256(processed / name) for name in DATA_FILES if (processed / name).is_file()},
        "machine": ndcg._machine(repo_root),
        "locust_exit_code": exit_code,
        "results": [asdict(row) for row in ordered(rows)],
        "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ended_at": ended_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seconds": round((ended_at - started_at).total_seconds(), 1),
    }
    (folder / "run.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    if not rows:
        print(
            f"shop shoppers run: Locust wrote no statistics (exit code {exit_code}); "
            f"see {folder / 'locust.log'}",
            file=sys.stderr,
        )
        return 1
    print(render_summary(run_id, profile, rows), end="")
    # Flushed before any error line: stderr is not buffered, a piped stdout is.
    print(f"Run folder: results/{run_id}/ (report.html, run.json)", flush=True)
    failures = sum(row.failures for row in rows if row.name != AGGREGATED)
    if exit_code != 0 or failures:
        print(
            f"shop shoppers run: {failures} failed requests (Locust exit code {exit_code}); see report.html",
            file=sys.stderr,
        )
        return 1
    return 0
