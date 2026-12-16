from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from shoptools import moduletest, odoodb, stack
from shoptools.cli import main


def test_unit_run_excludes_es_tests() -> None:
    assert moduletest.test_tags(with_es=False) == "/website_sale_lost_demand,-es"
    assert moduletest.test_tags(with_es=True) == "/website_sale_lost_demand"


def test_command_targets_only_the_test_database() -> None:
    command = moduletest.run_command(Path("/repo"), with_es=False)

    assert command[command.index("-d") + 1] == "shop_test"
    assert "--db-filter=^shop_test$" in command
    assert "--http-port=8079" in command
    assert "--stop-after-init" in command
    assert command[command.index("-i") + 1] == "website_sale_lost_demand"
    assert command[:2] == ["docker", "compose"]
    assert "-T" in command  # no terminal: stdin is closed as well


def test_summary_uses_the_last_line() -> None:
    log = (
        "INFO shop_test odoo.tests.result: 0 failed, 0 error(s) of 0 tests when loading database\n"
        "INFO shop_test odoo.tests.result: 1 failed, 2 error(s) of 14 tests when loading database\n"
    )

    assert moduletest.parse_summary(log) == (1, 2, 14)


def test_no_summary() -> None:
    assert moduletest.parse_summary("CRITICAL Failed to initialize database") is None


def test_failure_lines_are_limited() -> None:
    log = "\n".join(["2026 ERROR shop_test x: boom"] * 30 + ["INFO fine"])

    assert len(moduletest.failure_lines(log)) == 20


def test_refuses_when_the_shop_database_is_the_test_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    values = {
        "ODOO_DB_NAME": "shop_test",
        "ODOO_ADMIN_LOGIN_PASSWORD": "fake",  # pragma: allowlist secret
        "ODOO_INTEGRATION_LOGIN": "integration",
    }
    (tmp_path / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")

    assert moduletest.run_module_tests(tmp_path, with_es=False) == 1
    assert "throwaway test database" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("cmdline", "expected"),
    [
        ("/usr/bin/python3\0/usr/bin/odoo\0--database\0shop\0", "shop"),
        ("/usr/bin/python3\0/usr/bin/odoo\0--database=shop\0", "shop"),
        ("/usr/bin/python3\0/usr/bin/odoo\0-d\0shop\0", "shop"),
        ("/usr/bin/python3\0/usr/bin/odoo\0", None),
        ("/usr/bin/python3\0/usr/bin/odoo\0--database\0", None),
    ],
)
def test_server_database_reads_the_command_line(cmdline: str, expected: str | None) -> None:
    assert moduletest.server_database(cmdline) == expected


def _completed(stdout: str, code: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=code, stdout=stdout, stderr="")


def test_refuses_a_server_that_runs_every_database_crons(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stack, "_run", lambda command, capture=False: _completed("/usr/bin/odoo\0"))

    with pytest.raises(odoodb.SetupError, match="docker compose restart odoo"):
        moduletest.require_isolated_server(Path("/repo"), "shop")


def test_refuses_a_server_of_another_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stack, "_run", lambda command, capture=False: _completed("odoo\0-d\0other\0"))

    with pytest.raises(odoodb.SetupError):
        moduletest.require_isolated_server(Path("/repo"), "shop")


def test_accepts_the_server_of_the_shop_database(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(
        stack,
        "_run",
        lambda command, capture=False: seen.append(command) or _completed("odoo\0--database\0shop\0"),
    )

    moduletest.require_isolated_server(Path("/repo"), "shop")
    assert seen[0][-3:] == ["odoo", "cat", "/proc/1/cmdline"]


@pytest.mark.parametrize(
    "cmdline", ["/usr/bin/odoo\0--max-cron-threads=0\0", "/usr/bin/odoo\x00--max-cron-threads\x000\x00"]
)
def test_accepts_a_server_without_cron_threads(monkeypatch: pytest.MonkeyPatch, cmdline: str) -> None:
    # the CI: no shop database, so docker/odoo/server_database.py turns the crons off
    monkeypatch.setattr(stack, "_run", lambda command, capture=False: _completed(cmdline))

    moduletest.require_isolated_server(Path("/repo"), "shop")


def test_cron_threads_other_than_zero_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        stack, "_run", lambda command, capture=False: _completed("odoo\0--max-cron-threads=2\0")
    )

    with pytest.raises(odoodb.SetupError):
        moduletest.require_isolated_server(Path("/repo"), "shop")


def test_unreadable_server_command_line_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stack, "_run", lambda command, capture=False: _completed("", code=1))

    with pytest.raises(odoodb.SetupError, match="command line"):
        moduletest.require_isolated_server(Path("/repo"), "shop")


def test_cli_passes_arguments_to_pytest(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(moduletest, "run_tool_tests", lambda root, args: seen.append(args) or 0)

    assert main(["test", "tools", "-k", "breaker"]) == 0
    assert seen == [["-k", "breaker"]]


def test_cli_module_options(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[bool, bool]] = []
    monkeypatch.setattr(
        moduletest, "run_module_tests", lambda root, with_es, keep_db: seen.append((with_es, keep_db)) or 0
    )

    assert main(["test", "module", "--es"]) == 0
    assert seen == [(True, False)]
