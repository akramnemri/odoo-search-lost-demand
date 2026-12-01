"""SPIKE 4.2 (never merged): the options compared. Every `log_event` path must never raise (except NAIVE)."""

import json
import logging
import os
import re
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime

from elasticsearch import ApiError, Elasticsearch, TransportError
from odoo import SUPERUSER_ID, api
from odoo.modules.registry import Registry
from odoo.tools import SQL

_logger = logging.getLogger("spike42")
ALLOWED = re.compile(r"shop-events-test-spike42-[a-z0-9-]+")
CRON = "lost_demand_spike.cron_flush"
CALL_TIMEOUT = 5.0
BATCH = 500
ERRORS = (ApiError, TransportError)


def stream():
    name = os.environ["SPIKE_STREAM"]
    if not ALLOWED.fullmatch(name):
        raise RuntimeError("SPIKE_STREAM must be a spike42 test stream")
    return name


def build_event(run_id, kind="search"):
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {
        "@timestamp": now,
        "event": {"id": str(uuid.uuid4()), "type": kind},
        "source": "shop",
        "traffic": "probe",
        "labels": {"run_id": run_id},
        "session": {"id": "0" * 64},
        "search": {
            "id": str(uuid.uuid4()),
            "query": "Spike Query",
            "query_normalized": "spike query",
            "result_count": 3,
            "took_ms": 7,
            "engine": "es_tuned_stock",
            "page": 1,
        },
    }


# --- sending (shared by every option) ---
_clients = {}


def client():
    pid = os.getpid()
    if pid not in _clients:
        _clients[pid] = Elasticsearch(
            os.environ["LOST_DEMAND_ES_URL"],
            basic_auth=(os.environ["LOST_DEMAND_ES_USERNAME"], os.environ["LOST_DEMAND_ES_PASSWORD"]),
            request_timeout=CALL_TIMEOUT,
            max_retries=0,
            retry_on_timeout=False,
        )
    return _clients[pid]


def send(events):
    """(final, retry): positions settled (201, 409, 400) and to retry (429, 5xx). Raises on a dead cluster."""
    operations = []
    for event in events:
        operations += [{"create": {"_id": event["event"]["id"]}}, event]
    answer = client().bulk(index=stream(), operations=operations, require_data_stream=True)
    final, retry = [], []
    for position, item in enumerate(answer["items"]):
        status = item["create"]["status"]
        if status == 429 or status >= 500:
            retry.append(position)
        else:
            final.append(position)
            if status not in (201, 409):
                # the type only: the reason can repeat what a shopper typed
                _logger.warning("spike refused status=%s type=%s", status, item["create"]["error"]["type"])
            elif status == 409:
                _logger.warning("spike duplicate refused")
    return final, retry


# --- database side ---
def insert_rows(cr, events, broken=False):
    table = SQL.identifier("spike_event_outbox_missing" if broken else "spike_event_outbox")
    cr.execute("SET LOCAL lock_timeout = '200ms'")
    for event in events:
        query = SQL(
            "INSERT INTO %s (event_id, payload, attempts, next_attempt_at)"
            " VALUES (%s, %s, 0, now() at time zone 'UTC')",
            table,
            event["event"]["id"],
            json.dumps(event),
        )
        cr.execute(query, log_exceptions=False)


def nudge(env):
    """Trigger the flush job unless a trigger already waits. A trigger taken by a running job is locked (its
    DELETE is not committed yet): SKIP LOCKED ignores it, so an event written after that job's last read still
    gets a run of its own."""
    cron = env.ref(CRON).sudo()
    env.cr.execute("SET LOCAL lock_timeout = '200ms'")
    env.cr.execute(
        "SELECT 1 FROM ir_cron_trigger WHERE cron_id = %s AND call_at <= now() at time zone 'UTC'"
        " LIMIT 1 FOR KEY SHARE SKIP LOCKED",
        [cron.id],
    )
    if not env.cr.fetchone():
        cron._trigger()


def short_cursor(env, events, broken):
    try:
        with env.registry.cursor() as own:
            own_env = env(cr=own)
            if events:
                insert_rows(own, events, broken)
            nudge(own_env)
    except Exception as error:
        what = "lost stage=own-cursor" if events else "nudge-failed"
        _logger.warning("spike %s error=%s", what, type(error).__name__)


def log_event(env, variant, event, fault=""):
    """Entry point of a request. Variants: 0, A1, A2, B, C, M (control: every-minute job only), NAIVE."""
    if variant == "0":
        return
    cr = env.cr
    broken = fault == "dberror"
    if fault == "die":  # the process dies right after the request's commit, before any later step
        cr.postcommit.add(lambda: os._exit(1))
    if variant in ("A1", "A2", "D", "M"):

        def precommit():
            try:
                with cr.savepoint(flush=False):
                    insert_rows(cr, [event], broken)
                    if variant == "A1":
                        env.ref(CRON).sudo()._trigger()
                        env.flush_all()
            except Exception as error:
                _logger.warning("spike lost stage=precommit error=%s", type(error).__name__)
                return
            if variant == "A2":
                cr.postcommit.add(lambda: short_cursor(env, [], False))
            elif variant == "D":
                cr.postcommit.add(lambda: NUDGER.wake(cr.dbname))

        cr.precommit.add(precommit)
    elif variant == "B":
        cr.postcommit.add(lambda: short_cursor(env, [event], broken))
    elif variant == "C":
        cr.postcommit.add(lambda: SENDER.put(event))
    elif variant == "NAIVE":  # negative control: a direct write in the request, no protection
        insert_rows(cr, [event], broken)
        env.ref(CRON).sudo()._trigger()
    else:
        raise ValueError("unknown spike variant")


# --- option C: a memory buffer and one sender thread per process ---
class Sender:
    LIMIT = 5000
    EVERY = 0.5

    def __init__(self):
        self.buffer = deque()
        self.pid = None
        self.lock = threading.Lock()
        self.dropped = 0

    def put(self, event):
        try:
            with self.lock:
                if self.pid != os.getpid():  # started after the fork, in the process that serves requests
                    self.pid = os.getpid()
                    self.buffer = deque()
                    threading.Thread(target=self.run, daemon=True, name="spike42-sender").start()
                if len(self.buffer) >= self.LIMIT:
                    self.dropped += 1
                    _logger.warning("spike lost stage=buffer-full total=%s", self.dropped)
                    return
                self.buffer.append(event)
        except Exception as error:
            _logger.warning("spike lost stage=buffer error=%s", type(error).__name__)

    def run(self):
        wait = self.EVERY
        while True:
            time.sleep(wait)
            batch = [self.buffer[i] for i in range(min(BATCH, len(self.buffer)))]
            if not batch:
                wait = self.EVERY
                continue
            try:
                _final, retry = send(batch)
                for _ in batch:
                    self.buffer.popleft()
                self.buffer.extend(batch[i] for i in retry)
                wait = 2.0 if retry else self.EVERY
            except Exception as error:
                _logger.warning("spike sender waits error=%s", type(error).__name__)
                wait = 2.0


SENDER = Sender()


# --- option D: one thread per process wakes the job, at most once per second; the rows are in the outbox already
class Nudger:
    EVERY = 1.0
    TRIES = 5

    def __init__(self):
        self.pid = None
        self.lock = threading.Lock()
        self.event = None
        self.dbname = None

    def wake(self, dbname):
        try:
            with self.lock:
                if self.pid != os.getpid():  # started after the fork, in the process that serves requests
                    self.pid = os.getpid()
                    self.event = threading.Event()
                    threading.Thread(target=self.run, daemon=True, name="spike42-nudger").start()
                self.dbname = dbname
            self.event.set()
        except Exception as error:
            _logger.warning("spike nudge-not-started error=%s", type(error).__name__)

    def run(self):
        while True:
            self.event.wait()
            time.sleep(self.EVERY)
            self.event.clear()
            for _ in range(self.TRIES):
                try:
                    with Registry(self.dbname).cursor() as cr:
                        nudge(api.Environment(cr, SUPERUSER_ID, {}))
                    break
                except Exception as error:
                    _logger.warning("spike nudge-retry error=%s", type(error).__name__)
                    time.sleep(0.2)


NUDGER = Nudger()
