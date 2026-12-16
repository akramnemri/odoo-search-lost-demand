"""docker/odoo/server_database.py: the development server names the shop database only once it is ready."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "docker" / "odoo" / "server_database.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("server_database", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server_database = _load()


def ready(_db: str) -> bool:
    return True


def not_ready(_db: str) -> bool:
    return False


@pytest.mark.parametrize("argv", [["odoo"], ["--"], ["odoo", "--dev=xml"], ["--log-level=debug"]])
def test_the_server_gets_the_shop_database_when_ready(argv: list[str]) -> None:
    assert server_database.extra_arguments(argv, "shop", ready) == ["--database", "shop"]


def test_no_argument_while_the_database_is_missing_or_uninitialized() -> None:
    # Odoo would create and initialize it at start (odoo/cli/server.py, main): a blank database.
    assert server_database.extra_arguments(["odoo"], "shop", not_ready) == []


@pytest.mark.parametrize(
    "argv",
    [
        ["odoo", "shell", "-d", "shop"],
        ["odoo", "scaffold", "x"],
        ["bash"],
        [],
        ["odoo", "-d", "other"],
        ["odoo", "--database=other"],
    ],
)
def test_other_commands_and_named_databases_are_left_alone(argv: list[str]) -> None:
    def must_not_ask(_db: str) -> bool:
        raise AssertionError("readiness checked for a command that does not need it")

    assert server_database.extra_arguments(argv, "shop", must_not_ask) == []


def test_no_shop_database_name_gives_no_argument() -> None:
    assert server_database.extra_arguments(["odoo"], "", ready) == []


def test_main_never_fails(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def broken(_db: str) -> bool:
        raise RuntimeError("no driver")

    monkeypatch.setenv("ODOO_DB_NAME", "shop")
    monkeypatch.setattr(server_database, "database_ready", broken)

    assert server_database.main(["odoo"]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no --database" in captured.err


def test_main_prints_one_argument_per_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ODOO_DB_NAME", "shop")
    monkeypatch.setattr(server_database, "database_ready", ready)

    assert server_database.main(["odoo"]) == 0
    assert capsys.readouterr().out.splitlines() == ["--database", "shop"]
