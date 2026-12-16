"""Prints the extra arguments of the development server: `--database <ODOO_DB_NAME>` once that database
is ready.

Why: the 19.0 cron threads run the scheduled jobs of `config['db_name'] or list_dbs(True)`
(odoo/service/server.py, cron_database_list), and list_dbs(True) is every database of the PostgreSQL user,
`dbfilter` notwithstanding (odoo/service/db.py, list_dbs). Without a database name the development server
also ran every cron on the throwaway `shop_test` of `uv run shop test module`, during its tests.

Why only when ready: with a database name the server creates and initializes a missing database at start
(odoo/cli/server.py, main), leaving a blank database with the login admin/admin; the shop database is
created only by `uv run shop db create`. A missing or uninitialized database gives `--max-cron-threads=0`
instead: a server without the shop database has no job to run, and must not run those of `shop_test` (the CI
starts the stack without a shop database). `uv run shop db create` and `reset` restart odoo at the end, so the
shop's own jobs start. An unreachable database or an error gives no argument (crons on every database), and
`uv run shop test module` then refuses to run.

Called by entrypoint.sh with the container command; prints one argument per line, explanations on stderr,
and never fails (an error means no argument). Connection: the libpq variables PGHOST, PGPORT, PGUSER,
PGPASSWORD of compose.yaml.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Sequence

ATTEMPTS = 10
RETRY_SECONDS = 3.0


def server_options(argv: Sequence[str]) -> list[str] | None:
    """The Odoo options when the command starts the server (as the official entrypoint reads it).

    None for another program or an Odoo subcommand."""
    if not argv:
        return None
    if argv[0] in ("odoo", "--"):
        options = list(argv[1:])
    elif argv[0].startswith("-"):
        options = list(argv)
    else:
        return None  # another program
    if options and not options[0].startswith("-"):
        return None  # an Odoo subcommand: shell, db, module, scaffold, ...
    return options


def names_a_database(options: Sequence[str]) -> bool:
    return any(option in ("-d", "--database") or option.startswith("--database=") for option in options)


class Unreachable(Exception):
    """PostgreSQL did not answer: whether the database exists is unknown."""


def extra_arguments(argv: Sequence[str], db_name: str, is_ready: Callable[[str], bool]) -> list[str]:
    options = server_options(argv)
    if options is None or not db_name or names_a_database(options):
        return []
    return ["--database", db_name] if is_ready(db_name) else ["--max-cron-threads=0"]


def database_ready(db_name: str) -> bool:  # pragma: no cover - needs PostgreSQL, checked in the container
    import psycopg2  # noqa: PLC0415 - in the Odoo image, not in the tools environment

    for attempt in range(1, ATTEMPTS + 1):
        try:
            with psycopg2.connect(dbname="postgres") as connection, connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
                if cursor.fetchone() is None:
                    _say(f"database {db_name!r} does not exist yet (uv run shop db create); crons off")
                    return False
            break
        except psycopg2.OperationalError as error:
            if attempt == ATTEMPTS:
                raise Unreachable(f"PostgreSQL unreachable: {str(error).strip()}") from error
            time.sleep(RETRY_SECONDS)
    connection = psycopg2.connect(dbname=db_name)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('ir_module_module') IS NOT NULL")
            if not cursor.fetchone()[0]:
                _say(f"database {db_name!r} is not initialized; crons off")
                return False
            cursor.execute("SELECT state FROM ir_module_module WHERE name = 'base'")
            row = cursor.fetchone()
            if row is None or row[0] != "installed":
                _say(f"database {db_name!r} is not initialized; crons off")
                return False
            return True
    finally:
        connection.close()


def _say(reason: str) -> None:
    print(f"lost-demand entrypoint: no --database ({reason})", file=sys.stderr)


def main(argv: Sequence[str]) -> int:
    try:
        arguments = extra_arguments(argv, os.environ.get("ODOO_DB_NAME", ""), database_ready)
    except Exception as error:  # noqa: BLE001 - never block the start of the shop
        _say(f"{type(error).__name__}: {error}; crons run on every database")
        return 0
    for argument in arguments:
        print(argument)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
