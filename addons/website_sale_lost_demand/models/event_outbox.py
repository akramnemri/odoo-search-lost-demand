"""Event outbox, its wake-up thread and its flush job (Task 4.3, option D of ADR-008).

How an event travels (docs/ai/01_ARCHITECTURE.md §9):
1. a controller (controllers/main.py) calls `_log_event(event)` while it builds a shop page; the event is kept
   for this transaction and written as a row by a pre-commit callback, inside a savepoint with a short lock
   timeout: an event exists if and only if the request commits. Any error there (table missing or locked) is
   caught, logged with its class name and counted: the shopper's page never fails because of an event;
2. after the commit, `WAKER` (one thread per Odoo process) asks for a run of the flush job with
   `ir.cron._trigger()` on a short cursor of its own, at most once per second and only if no trigger waits;
   the trigger is dated a few seconds early and the job takes rows due a few seconds ahead, because the Docker
   host's clock can step back (CLOCK_SLACK_SECONDS);
3. the job (`_cron_send_events`) sends the rows in bulk (services/event_sender.py), deletes the settled ones
   and gives the others a later retry. Its every-minute run is the safety net: retries, and catch-up after an
   Elasticsearch outage or a missed wake-up.

Rules (CLAUDE.md, ADR-008): the request never calls Elasticsearch and never waits for the thread; the job
never raises for an Elasticsearch problem; only the shop's database sends (`serves_the_shop`); rows older
than the retention (default 24 h) are dropped with a logged count, so the table cannot grow without limit.
Logs never hold a payload, a query or Elasticsearch's error reason, only counts, IDs and class names.
"""

import json
import logging
import os
import threading
import time
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields, models
from odoo.modules.registry import Registry
from odoo.tools import SQL

from ..services.config import ConfigError
from ..services.es_client import DeadlineExceeded, describe_error
from ..services.event_sender import STREAM, send_events
from ..services.index_sync import retry_delay
from . import res_config_settings
from .index_queue import serves_the_shop

_logger = logging.getLogger(__name__)

CRON_XMLID = "website_sale_lost_demand.ir_cron_event_flush"
PENDING_KEY = "website_sale_lost_demand.event_outbox"  # cr.precommit.data key: events of this transaction
RETENTION_PARAMETER = "website_sale_lost_demand.event_retention_hours"
DEFAULT_RETENTION_HOURS = 24
LOCK_TIMEOUT = "200ms"  # the outbox write and the wake-up never wait longer for a lock
BATCH_SIZE = 500  # events per bulk request
SEND_TIMEOUT_SECONDS = 30.0  # hard deadline of one bulk request of the job
TIME_BUDGET_SECONDS = 50.0  # then the job stops and asks to run again
# The clock of the Docker host can step back by up to ~0.9 s (seen 2026-12-04, about once a minute). Triggers
# are dated this much earlier and rows count as due this much early, so a step back never leaves an event
# waiting for the every-minute run (docs/report/kit/engineering-log.md, "missed wake-ups").
CLOCK_SLACK_SECONDS = 5
# The table the request writes to; a test points it at a missing table to check that the page survives.
WRITE_TABLE = "lost_demand_event_outbox"


class _Lost:
    """Events lost on the writing side since the process started (a counter for the logs)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.total = 0

    def record(self, stage, error):
        with self._lock:
            self.total += 1
            total = self.total
        _logger.warning(
            "Shop event lost: stage=%s error=%s lost_since_start=%s", stage, type(error).__name__, total
        )


LOST = _Lost()


def _nudge(env):
    """Trigger the flush job unless a trigger already waits. A trigger taken by a running job is locked (its
    DELETE is not committed yet): SKIP LOCKED ignores it, so an event written after that job's last read still
    gets a run of its own (spike 4.2). The trigger is dated CLOCK_SLACK_SECONDS early (clock steps)."""
    cron = env.ref(CRON_XMLID, raise_if_not_found=False)
    if not cron:
        return
    env.cr.execute(SQL("SET LOCAL lock_timeout = %s", LOCK_TIMEOUT))
    env.cr.execute(
        SQL(
            "SELECT id, call_at FROM ir_cron_trigger WHERE cron_id = %s "
            "AND call_at <= now() at time zone 'UTC' "
            "LIMIT 1 FOR KEY SHARE SKIP LOCKED",
            cron.id,
        )
    )
    waiting = env.cr.fetchone()
    if waiting:
        _logger.debug("Event flush wake-up skipped: trigger %s (call_at %s) waits", *waiting)
        return
    # Dated a little earlier: with `now`, a clock step back right after would leave the trigger in the future
    # for the cron thread, which then sleeps until its next 60 s poll (ir_cron.py `_get_ready_sql_condition`).
    trigger = cron.sudo()._trigger(fields.Datetime.now() - timedelta(seconds=CLOCK_SLACK_SECONDS))
    _logger.debug("Event flush wake-up: trigger %s (call_at %s)", trigger.id, trigger.call_at)


class Waker:
    """One thread per Odoo process wakes the flush job after commits that wrote events.

    `wake()` only sets a flag (called from a post-commit hook: it must return at once). The thread nudges the
    job, then sleeps one second before it looks at the flag again: at most one wake-up per second, and events
    committed meanwhile ride on the next one. Started lazily in the process that serves requests: a prefork
    worker forked after the import gets its own thread (process ID check)."""

    EVERY = 1.0
    TRIES = 5
    RETRY_PAUSE = 0.2

    def __init__(self):
        self._lock = threading.Lock()
        self._pid = None
        self._flag = None
        self._databases = set()

    def wake(self, dbname):
        try:
            with self._lock:
                if self._pid != os.getpid():
                    self._pid = os.getpid()
                    self._flag = threading.Event()
                    self._databases = set()
                    threading.Thread(target=self._run, daemon=True, name="lost-demand-event-waker").start()
                self._databases.add(dbname)
            self._flag.set()
        except Exception as error:  # a post-commit hook must never raise
            _logger.warning("Event flush wake-up not started: error=%s", type(error).__name__)

    def _run(self):
        flag = self._flag
        while True:
            flag.wait()
            flag.clear()
            with self._lock:
                databases, self._databases = self._databases, set()
            for dbname in sorted(databases):
                self._nudge_database(dbname)
            time.sleep(self.EVERY)

    def _nudge_database(self, dbname):
        for attempt in range(1, self.TRIES + 1):
            try:
                with Registry(dbname).cursor() as cr:
                    _nudge(api.Environment(cr, SUPERUSER_ID, {}))
                return
            except Exception as error:  # the every-minute run is the safety net
                if attempt == self.TRIES:
                    _logger.warning("Event flush wake-up failed: error=%s", type(error).__name__)
                else:
                    time.sleep(self.RETRY_PAUSE)


WAKER = Waker()


class LostDemandEventOutbox(models.Model):
    _name = "lost_demand.event.outbox"
    _description = "Shop event outbox"
    _order = "id"
    _log_access = False  # rows live seconds; enqueued_at says when

    event_id = fields.Char(string="Event ID", required=True)
    payload = fields.Text(string="Event (JSON)", required=True)
    enqueued_at = fields.Datetime(
        string="Enqueued at", required=True, default=fields.Datetime.now, index=True
    )
    next_attempt_at = fields.Datetime(
        string="Next attempt at", required=True, default=fields.Datetime.now, index=True
    )
    attempts = fields.Integer(
        string="Retries", default=0, help="How many times Elasticsearch asked to retry it."
    )

    # --- writing side: called by the shop's controllers, inside the shopper's transaction ---

    @api.model
    def _log_event(self, event):
        """Queue `event` (a dict of services/events.py) for this transaction. Never raises."""
        try:
            payload = json.dumps(event, separators=(",", ":"))
            event_id = event["event"]["id"]
            precommit = self.env.cr.precommit
            pending = precommit.data.get(PENDING_KEY)
            if pending is None:
                pending = precommit.data[PENDING_KEY] = []
                precommit.add(self._write_pending)
            pending.append((event_id, payload))
        except Exception as error:  # logging an event never breaks a page
            LOST.record("queue", error)

    def _write_pending(self):
        """Pre-commit callback: the events of the transaction as outbox rows, in a savepoint."""
        cr = self.env.cr
        pending = cr.precommit.data.pop(PENDING_KEY, [])
        if not pending:
            return
        try:
            with cr.savepoint(flush=False):
                cr.execute(SQL("SET LOCAL lock_timeout = %s", LOCK_TIMEOUT))
                values = SQL(", ").join(
                    SQL(
                        "(%s, %s, now() at time zone 'UTC', now() at time zone 'UTC', 0)",
                        event_id,
                        payload,
                    )
                    for event_id, payload in pending
                )
                # log_exceptions=False: Odoo would log the failed query, and the payload holds the query text.
                cr.execute(
                    SQL(
                        "INSERT INTO %s (event_id, payload, enqueued_at, next_attempt_at, attempts) "
                        "VALUES %s",
                        SQL.identifier(WRITE_TABLE),
                        values,
                    ),
                    log_exceptions=False,
                )
                cr.execute(SQL("SET LOCAL lock_timeout TO DEFAULT"))
        except Exception as error:  # the shopper's transaction goes on without the events
            for _event in pending:
                LOST.record("outbox", error)
            return
        dbname = cr.dbname
        cr.postcommit.add(lambda: WAKER.wake(dbname))

    # --- reading side: the flush job ---

    @api.model
    def _cron_send_events(self):
        """Scheduled action (every minute, and when woken). Commits after each batch."""
        self._drop_expired()
        if not serves_the_shop(self.env.cr.dbname):
            return
        result = self._send_events(commit=True)
        if result["delivered"] or result["refused"] or result["duplicates"]:
            _logger.info(
                "Shop events sent: %s delivered, %s already stored, %s refused, %s to retry",
                result["delivered"],
                result["duplicates"],
                result["refused"],
                result["retry"],
            )

    @api.model
    def _retention_hours(self):
        raw = self.env["ir.config_parameter"].sudo().get_param(RETENTION_PARAMETER, DEFAULT_RETENTION_HOURS)
        try:
            hours = float(raw)
        except (TypeError, ValueError):
            return DEFAULT_RETENTION_HOURS
        return hours if hours > 0 else DEFAULT_RETENTION_HOURS

    @api.model
    def _drop_expired(self):
        """Delete rows older than the retention (Elasticsearch down for long); returns how many."""
        limit = fields.Datetime.now() - timedelta(hours=self._retention_hours())
        self.env.cr.execute(SQL("DELETE FROM lost_demand_event_outbox WHERE enqueued_at < %s", limit))
        dropped = self.env.cr.rowcount
        if dropped:
            _logger.warning(
                "Shop events dropped: %s older than %s h were never delivered",
                dropped,
                self._retention_hours(),
            )
        return dropped

    @api.model
    def _send_events(self, commit=False, stream=STREAM, budget=TIME_BUDGET_SECONDS):
        """Send due rows. `commit=False` (tests, shell) keeps everything in the caller's transaction."""
        result = {"delivered": 0, "duplicates": 0, "refused": 0, "retry": 0, "waiting": ""}
        started = time.monotonic()
        try:
            service = res_config_settings.get_es_service()
        except ConfigError as error:
            result["waiting"] = f"Elasticsearch is not configured: {error}"
            return result
        errors = (*service.client_errors(), DeadlineExceeded)
        while time.monotonic() - started < budget:
            rows = self._due_rows()
            if not rows:
                break
            events = [json.loads(payload) for _row, payload in rows]
            try:
                outcome = service.admin_call(
                    lambda client, e=events: send_events(client, e, stream), SEND_TIMEOUT_SECONDS
                )
            except errors as error:
                # The request failed as a whole: every row waits for the next run, unchanged.
                result["waiting"] = f"Elasticsearch unreachable: {type(error).__name__}"
                _logger.warning("Shop events wait: %s rows, %s", len(rows), describe_error(error)[:80])
                break
            self._settle(rows, outcome)
            for key in ("delivered", "duplicates", "refused", "retry"):
                result[key] += len(getattr(outcome, key))
            if outcome.error_types:
                # Types and statuses only: Elasticsearch's reason may repeat what a shopper typed.
                _logger.warning("Shop events not stored: %s", dict(sorted(outcome.error_types.items())))
            if commit:
                self.env["ir.cron"]._commit_progress(len(rows))
            else:
                self.env.flush_all()
        if commit and not result["waiting"] and self._due_rows(limit=1):
            self.env["ir.cron"]._commit_progress(remaining=1)
        return result

    @api.model
    def _due_rows(self, limit=BATCH_SIZE):
        """(row ID, payload) of rows due now, oldest first; rows another run holds are skipped."""
        self.env.flush_all()
        self.env.cr.execute(
            SQL(
                # The database's clock, as the writer's: Python's fields.Datetime.now() drops the
                # microseconds and would skip a row written earlier in the same second. With the slack, a
                # row written just before a clock step back is not "in the future" for the run it woke.
                "SELECT id, payload FROM lost_demand_event_outbox "
                "WHERE next_attempt_at <= clock_timestamp() at time zone 'UTC' + make_interval(secs => %s) "
                "ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED",
                CLOCK_SLACK_SECONDS,
                limit,
            )
        )
        return self.env.cr.fetchall()

    @api.model
    def _settle(self, rows, outcome):
        """Delete the settled rows (delivered, already stored, refused); give the others a later retry."""
        self.invalidate_model()  # the rows were read with SQL; the cache must not answer for them
        settled = [rows[position][0] for position in outcome.settled]
        if settled:
            self.env.cr.execute(SQL("DELETE FROM lost_demand_event_outbox WHERE id = ANY(%s)", settled))
        now = fields.Datetime.now()
        for position in outcome.retry:
            row = self.browse(rows[position][0])
            attempts = row.attempts + 1
            row.write(
                {"attempts": attempts, "next_attempt_at": now + timedelta(seconds=retry_delay(attempts))}
            )
        self.env.flush_all()
        self.invalidate_model()

    @api.model
    def _backlog(self):
        """(waiting rows, oldest enqueued_at or False)."""
        outbox = self.sudo()
        return outbox.search_count([]), outbox.search([], order="enqueued_at", limit=1).enqueued_at
