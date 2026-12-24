"""How the running shop is set up, for the metadata of a virtual-shopper run (Task 8.0b, protocol v1.3 §7).

The number of Odoo workers and the background order e-mails change every speed figure, and earlier runs did
not record them. Read from the running containers, not from the files they were started from:

- workers: `--workers` of the server process (PID 1 of the `odoo` container), else `workers` of its
  configuration file, else 0 (Odoo's default: one threaded process);
- background e-mails: the system parameter `sale.async_emails` (set by odoo_scripts/configure_shop.py),
  read in PostgreSQL because the integration user may not read system parameters;
- memory: the limit of each container and what Docker has in total.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from shoptools import odoodb, stack

Runner = Callable[..., subprocess.CompletedProcess[str]]
TIMEOUT_S = 60
SERVICES = ("db", "elasticsearch", "kibana", "odoo")
ASYNC_EMAILS_SQL = "SELECT value FROM ir_config_parameter WHERE key = 'sale.async_emails'"
# Runs inside the odoo container and prints the number of workers only: nothing else of the command line or of
# the configuration file (it holds the master password) leaves the container.
WORKERS_PROGRAM = """
import configparser, os
arguments = open("/proc/1/cmdline", encoding="utf-8").read().split("\\0")
found = None
for index, argument in enumerate(arguments):
    if argument.startswith("--workers="):
        found = argument.split("=", 1)[1]
    elif argument == "--workers":
        found = arguments[index + 1]
if found is None:
    parser = configparser.RawConfigParser()
    parser.read(os.environ["ODOO_RC"])
    found = parser.get("options", "workers", fallback="0")
print(int(found))
"""


class SetupReadError(Exception):
    pass


@dataclass(frozen=True)
class ShopSetup:
    odoo_workers: int
    async_emails: bool
    memory_limits_mb: dict[str, int]  # by service; 0 = no limit; a stopped service is absent
    docker_memory_mb: int


def _output(run: Runner, command: Sequence[str], what: str) -> str:
    try:
        result = run(
            list(command),
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
            timeout=TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SetupReadError(f"cannot read {what}: {type(error).__name__}") from error
    if result.returncode != 0:
        raise SetupReadError(f"cannot read {what}: {result.stderr.strip()[:200]}")
    return result.stdout.strip()


def _memory_limits(repo_root: Path, run: Runner) -> dict[str, int]:
    limits = {}
    for service in SERVICES:
        container = _output(
            run, stack.compose_command(repo_root, "ps", "-q", service), f"the {service} container"
        )
        if container:
            limit = _output(
                run,
                ["docker", "inspect", "--format", "{{.HostConfig.Memory}}", container],
                f"the memory limit of {service}",
            )
            limits[service] = round(int(limit) / 2**20)
    return limits


def read_setup(repo_root: Path, run: Runner = subprocess.run) -> ShopSetup:
    """Raises SetupReadError when any part cannot be read: a half-known set-up is not recorded as known."""
    try:
        db_name = odoodb.read_settings(repo_root / ".env").db_name
    except odoodb.SetupError as error:
        raise SetupReadError(str(error)) from error
    inside_odoo = stack.compose_command(repo_root, "exec", "-T", "odoo", "python3", "-c", WORKERS_PROGRAM)
    inside_db = stack.compose_command(
        repo_root, "exec", "-T", "db", "psql", "-U", "odoo", "-d", db_name, "-tAc", ASYNC_EMAILS_SQL
    )
    try:
        return ShopSetup(
            odoo_workers=int(_output(run, inside_odoo, "the number of Odoo workers")),
            # Odoo stores a true parameter as "True" and deletes a false one; `str2bool` also takes "1".
            async_emails=_output(run, inside_db, "sale.async_emails").lower() in ("true", "1"),
            memory_limits_mb=_memory_limits(repo_root, run),
            docker_memory_mb=round(
                int(_output(run, ["docker", "info", "--format", "{{.MemTotal}}"], "Docker's memory")) / 2**20
            ),
        )
    except ValueError as error:
        raise SetupReadError(f"unexpected answer: {error}") from error
