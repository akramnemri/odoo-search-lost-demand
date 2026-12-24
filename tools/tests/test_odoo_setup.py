"""Reading the set-up of the running shop (Task 8.0b), with a fake Docker."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path
from typing import Any

import pytest

from shoptools import odoo_setup, shoppers_run

REPO_ROOT = Path(__file__).resolve().parents[2]


class FakeDocker:
    def __init__(self, workers: str = "4", emails: str = "True", code: int = 0) -> None:
        self.workers, self.emails, self.code = workers, emails, code

    def __call__(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if "ps" in command:
            out = "" if command[-1] == "kibana" else f"id-{command[-1]}"  # Kibana is stopped
        elif "inspect" in command:
            out = str(1536 * 2**20) if command[-1] == "id-odoo" else "0"
        elif "psql" in command:
            out = self.emails
        elif "info" in command:
            out = str(12 * 2**30)
        else:
            out = self.workers
        return subprocess.CompletedProcess(command, self.code, out + "\n", "it broke")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    lines = ["ODOO_DB_NAME=shop", "ODOO_ADMIN_LOGIN_PASSWORD=x", "ODOO_INTEGRATION_LOGIN=i"]
    (tmp_path / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tmp_path


def test_reads_the_running_containers(repo: Path) -> None:
    setup = odoo_setup.read_setup(repo, FakeDocker())
    assert (setup.odoo_workers, setup.async_emails, setup.docker_memory_mb) == (4, True, 12288)
    assert setup.memory_limits_mb == {"db": 0, "elasticsearch": 0, "odoo": 1536}


def test_a_missing_parameter_means_no_background_emails(repo: Path) -> None:
    assert odoo_setup.read_setup(repo, FakeDocker(emails="")).async_emails is False


@pytest.mark.parametrize("docker", [FakeDocker(code=1), FakeDocker(workers="four")])
def test_an_unreadable_setup_is_an_error(repo: Path, docker: FakeDocker) -> None:
    with pytest.raises(odoo_setup.SetupReadError):
        odoo_setup.read_setup(repo, docker)


def test_no_env_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(odoo_setup.SetupReadError, match=".env"):
        odoo_setup.read_setup(tmp_path, FakeDocker())


@pytest.mark.parametrize(
    ("cmdline", "expected"),
    [
        ("python3\0/usr/bin/odoo\0--workers=4\0--database\0shop\0", "4"),
        ("odoo\0--workers\0" + "2\0", "2"),
        ("odoo\0--database\0shop\0", "3"),  # the configuration file
    ],
)
def test_workers_program_prefers_the_command_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    cmdline: str,
    expected: str,
) -> None:
    config = tmp_path / "odoo.conf"
    config.write_text("[options]\nadmin_passwd = 50%off\nworkers = 3\n", encoding="utf-8")
    monkeypatch.setenv("ODOO_RC", str(config))
    fake_open = lambda *_, **__: io.StringIO(cmdline)  # noqa: E731
    exec(odoo_setup.WORKERS_PROGRAM, {"open": fake_open})  # noqa: S102 - our own constant
    assert capsys.readouterr().out == f"{expected}\n"


def test_load_test_override_matches_the_speed_profile() -> None:
    text = (REPO_ROOT / "compose.loadtest.yaml").read_text(encoding="utf-8")
    settings = [line for line in text.splitlines() if not line.startswith("#")]
    workers = shoppers_run.read_profiles(REPO_ROOT)[0]["speed"].odoo_workers
    assert settings == ["services:", "  odoo:", f'    command: ["odoo", "--workers={workers}"]']
