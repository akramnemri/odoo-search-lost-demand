"""Spike 4.2 measurements; runs in spike-bench (standard library + psycopg2). Output: JSON lines in /out."""

import argparse
import base64
import http.client
import json
import os
import random
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import psycopg2

STREAM = os.environ["SPIKE_STREAM"]
assert STREAM.startswith("shop-events-test-spike42-")
AUTH = "Basic " + base64.b64encode(f"shop_tools:{os.environ['ES_PASSWORD']}".encode()).decode()
HOST = ("spike-odoo", 8069)
SEED = 42
# Words written by hand, not from the evaluation query sets.
WORDS = [
    "chair",
    "laptop",
    "dog toy",
    "usb cable",
    "lamp",
    "red shoes",
    "kitchen knife",
    "phone case",
    "garden hose",
    "backpack",
]


def es(method, path, body=None):
    request = urllib.request.Request(
        "http://elasticsearch:9200" + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": AUTH, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        return error.code, {}
    except OSError:
        return 0, {}


def sql(query, args=None):
    with (
        psycopg2.connect(host="spike-db", user="odoo", dbname="shop") as connection,
        connection.cursor() as cr,
    ):
        cr.execute(query, args)
        return cr.fetchall() if cr.description else None


class Shopper:
    def __init__(self):
        self.cookie = ""
        self.connection = None

    def get(self, path, timeout=60, **spike):
        headers = {f"X-Spike-{k}": v for k, v in spike.items()}
        if self.cookie:
            headers["Cookie"] = self.cookie
        for attempt in (1, 2):
            fresh = self.connection is None
            if fresh:
                self.connection = http.client.HTTPConnection(*HOST, timeout=timeout)
            started = time.perf_counter()
            try:
                self.connection.request("GET", path, headers=headers)
                answer = self.connection.getresponse()
                body = answer.read()
            except (http.client.HTTPException, OSError):
                self.connection = None
                if fresh or attempt == 2:
                    raise
                continue
            spent = (time.perf_counter() - started) * 1000
            if answer.will_close:
                self.connection = None
            cookie = answer.getheader("Set-Cookie")
            if cookie and "session_id=" in cookie and not self.cookie:
                self.cookie = cookie.split(";")[0]
            return answer.status, body, spent, answer


def quantile(values, q):
    values = sorted(values)
    if not values:
        return None
    position = q * (len(values) - 1)
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def emit(record):
    record = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "sha": ARGS.sha,
        "label": ARGS.label,
        **record,
    }
    with Path("/out/runs.jsonl").open("a") as out:
        out.write(json.dumps(record) + "\n")
    print(json.dumps({k: v for k, v in record.items() if k != "raw"}), flush=True)


class Watch(threading.Thread):
    """Polls Elasticsearch every 100 ms until every event given to it is searchable."""

    def __init__(self):
        super().__init__(daemon=True)
        self.pending, self.found, self.lock, self.stopping = {}, {}, threading.Lock(), False

    def add(self, event_id, stamp):
        with self.lock:
            self.pending[event_id] = stamp

    def run(self):
        while not self.stopping:
            with self.lock:
                ids = list(self.pending)[:1000]
            if ids:
                query = {"size": len(ids), "_source": ["event.id"], "query": {"terms": {"event.id": ids}}}
                _status, body = es("POST", f"/{STREAM}/_search?ignore_unavailable=true", query)
                seen = time.time()
                with self.lock:
                    for hit in body.get("hits", {}).get("hits", []):
                        event_id = hit["_source"]["event"]["id"]
                        stamp = self.pending.pop(event_id, None)
                        if stamp is not None:
                            self.found[event_id] = seen - stamp
            time.sleep(0.1)


def seconds(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def delay(variant, rate, count, path="/spike/event", wait=130, between=None, **extra):
    """Send `count` events at `rate` per second; wait until searchable. between(i): a fault timeline hook."""
    run = uuid.uuid4().hex
    watch = Watch()
    watch.start()
    local = threading.local()
    failures, spents, modes = [], [], set()

    def one(index):
        if not hasattr(local, "shopper"):
            local.shopper = Shopper()
        try:
            status, body, spent, _answer = local.shopper.get(path, Variant=variant, Run=run, **extra)
        except (OSError, http.client.HTTPException) as error:
            failures.append(type(error).__name__)
            return
        spents.append(spent)
        if status != 200:
            failures.append(status)
            return
        event_id, stamp, mode = body.decode().split()
        modes.add(mode)
        watch.add(event_id, seconds(stamp))

    start = time.time()
    with ThreadPoolExecutor(8) as pool:
        for index in range(count):
            time.sleep(max(0, start + index / rate - time.time()))
            if between:
                between(index)
            pool.submit(one, index)
    sent_at = time.time()
    while watch.pending and time.time() - sent_at < wait:
        time.sleep(0.2)
    watch.stopping = True
    time.sleep(1.5)
    body = es(
        "POST",
        f"/{STREAM}/_search?ignore_unavailable=true",
        {
            "size": 0,
            "track_total_hits": True,
            "query": {"term": {"labels.run_id": run}},
            "aggs": {"ids": {"cardinality": {"field": "event.id", "precision_threshold": 40000}}},
        },
    )[1]
    stored = body.get("hits", {}).get("total", {}).get("value", -1)
    unique = body.get("aggregations", {}).get("ids", {}).get("value", -1)
    found = list(watch.found.values())
    emit(
        {
            "kind": "delay",
            "variant": variant,
            "rate": rate,
            "asked": count,
            "failures": failures[:5],
            "n_failures": len(failures),
            "found": len(found),
            "missing": len(watch.pending),
            "stored": stored,
            "unique": unique,
            "p50_s": quantile(found, 0.5),
            "p95_s": quantile(found, 0.95),
            "max_s": max(found, default=None),
            "req_p50_ms": quantile(spents, 0.5),
            "req_p95_ms": quantile(spents, 0.95),
            "req_max_ms": max(spents, default=None),
            "modes": sorted(modes),
            "path": path,
            "extra": extra,
            "raw": found,
        }
    )


def pages():
    shopper = Shopper()
    products = []
    for (product_id,) in sql(
        "SELECT id FROM product_template WHERE is_published AND sale_ok ORDER BY id LIMIT 10"
    ):
        path = f"/shop/{product_id}"
        for _ in range(4):
            status, _body, _spent, answer = shopper.get(path)
            if status not in (301, 302, 303, 308):
                break
            path = answer.getheader("Location").replace("http://spike-odoo:8069", "")
        assert status == 200, (path, status)
        products.append(path)
    searches = ["/shop?search=" + word.replace(" ", "+") for word in WORDS]
    return searches, products


def latency(variants, rounds):
    rng = random.Random(SEED)
    searches, products = pages()
    shopper = Shopper()
    for path in (searches + products) * 2:  # warm up
        shopper.get(path)
    data = {v: {"search": [], "product": []} for v in variants}
    bad = {}
    for _round in range(rounds):
        order = variants[:]
        rng.shuffle(order)
        for variant in order:
            got = {"search": [], "product": []}
            for kind, paths in (("search", searches), ("product", products)):
                for path in paths:
                    status, _b, spent, _a = shopper.get(
                        path, Variant=variant.replace("0b", "0"), Run="latency"
                    )
                    if status != 200:
                        bad[variant] = bad.get(variant, 0) + 1
                    got[kind].append(round(spent, 2))
            for kind in got:
                data[variant][kind].append(got[kind])
            time.sleep(2)
    for kind in ("search", "product"):
        base = data["0"][kind]
        for variant in variants:
            own = data[variant][kind]
            boot = random.Random(SEED)
            medians, p95s = [], []

            def stats(chosen, own=own, base=base):
                diffs = [a - b for r in chosen for a, b in zip(own[r], base[r], strict=True)]
                flat = [a for r in chosen for a in own[r]]
                ref = [b for r in chosen for b in base[r]]
                return quantile(diffs, 0.5), quantile(flat, 0.95) - quantile(ref, 0.95)

            median, p95 = stats(range(rounds))
            for _ in range(2000):
                a, b = stats([boot.randrange(rounds) for _ in range(rounds)])
                medians.append(a)
                p95s.append(b)
            flat = [x for r in own for x in r]
            emit(
                {
                    "kind": "latency",
                    "page": kind,
                    "variant": variant,
                    "n": len(flat),
                    "bad": bad.get(variant, 0),
                    "p50_ms": quantile(flat, 0.5),
                    "p95_ms": quantile(flat, 0.95),
                    "diff_median": median,
                    "diff_median_ci": [quantile(medians, 0.025), quantile(medians, 0.975)],
                    "diff_p95": p95,
                    "diff_p95_ci": [quantile(p95s, 0.025), quantile(p95s, 0.975)],
                    "raw": own,
                }
            )


def mode(value):
    Path("/ctl/mode").write_text(value)


def outage(variants, how, count=60, rate=2):
    """Events start, Elasticsearch fails after 5 s for 20 s, then comes back; with option 0 as reference."""
    for variant in variants:

        def between(index):
            if index == 10:
                mode(how)
            elif index == 50:
                mode("ok")

        delay(variant, rate, count, between=between)
        mode("ok")
        time.sleep(3)


def outage_pages(variants, how, rounds=6):
    """Product pages (no search call) in the same outage, options in random order."""
    _s, products = pages()
    rng = random.Random(SEED)
    shopper = Shopper()
    for path in products * 2:
        shopper.get(path)
    mode(how)
    time.sleep(1)
    data, bad = {v: [] for v in variants}, 0
    for _ in range(rounds):
        order = variants[:]
        rng.shuffle(order)
        for variant in order:
            for path in products:
                status, _b, spent, _a = shopper.get(path, Variant=variant.replace("0b", "0"), Run="outage")
                bad += status != 200
                data[variant].append(round(spent, 2))
            time.sleep(1)
    mode("ok")
    for variant in variants:
        diffs = [a - b for a, b in zip(data[variant], data["0"], strict=True)]
        emit(
            {
                "kind": "outage_pages",
                "how": how,
                "variant": variant,
                "n": len(data[variant]),
                "bad": bad,
                "p50_ms": quantile(data[variant], 0.5),
                "p95_ms": quantile(data[variant], 0.95),
                "diff_median": quantile(diffs, 0.5),
                "raw": data[variant],
            }
        )


def faults(variants):
    for variant in variants:
        for fault in ("", "dberror", "rollback", "retry", "badtype"):
            run = uuid.uuid4().hex
            statuses, spents = [], []
            for _ in range(5):
                status, _b, spent, _a = Shopper().get(
                    "/spike/event", Variant=variant, Fault=fault, Run=run, Key=uuid.uuid4().hex
                )
                statuses.append(status)
                spents.append(round(spent))
            time.sleep(5)
            body = es(
                "POST",
                f"/{STREAM}/_search",
                {
                    "size": 0,
                    "query": {"term": {"labels.run_id": run}},
                    "aggs": {"i": {"cardinality": {"field": "event.id"}}},
                },
            )[1]
            emit(
                {
                    "kind": "fault",
                    "variant": variant,
                    "fault": fault or "none",
                    "statuses": statuses,
                    "ms": spents,
                    "stored": body.get("hits", {}).get("total", {}).get("value"),
                    "unique": body.get("aggregations", {}).get("i", {}).get("value"),
                }
            )


def locked(variants):
    for variant in variants:
        connection = psycopg2.connect(host="spike-db", user="odoo", dbname="shop")
        connection.cursor().execute("LOCK TABLE spike_event_outbox IN ACCESS EXCLUSIVE MODE")
        statuses, spents = [], []
        for _ in range(5):
            try:
                status, _b, spent, _a = Shopper().get(
                    "/spike/event", timeout=10, Variant=variant, Run="locked"
                )
            except OSError as error:
                status, spent = type(error).__name__, 10000
            statuses.append(status)
            spents.append(round(spent))
        connection.rollback()
        connection.close()
        emit({"kind": "locked", "variant": variant, "statuses": statuses, "ms": spents})
        time.sleep(2)


def busy(variants):
    for variant in variants:
        cron_ids = [
            r[0]
            for r in sql(
                "SELECT res_id FROM ir_model_data WHERE module='lost_demand_spike'"
                " AND model='ir.cron' AND name LIKE 'cron_block%%'"
            )
        ]
        sql(
            "INSERT INTO ir_cron_trigger (cron_id, call_at) SELECT unnest(%s), now() at time zone 'UTC'",
            [cron_ids],
        )
        with psycopg2.connect(host="spike-db", user="odoo", dbname="postgres") as connection:
            connection.cursor().execute("SELECT pg_notify('cron_trigger', 'shop')")
        time.sleep(3)
        delay(variant, 2, 40)
        time.sleep(50)


def count():
    """Backlog and what is stored, for the kill tests."""
    status, body = es(
        "POST",
        f"/{STREAM}/_search",
        {
            "size": 0,
            "track_total_hits": True,
            "query": {"term": {"labels.run_id": ARGS.label}},
            "aggs": {"i": {"cardinality": {"field": "event.id", "precision_threshold": 40000}}},
        },
    )
    emit(
        {
            "kind": "count",
            "status": status,
            "stored": body.get("hits", {}).get("total", {}).get("value"),
            "unique": body.get("aggregations", {}).get("i", {}).get("value"),
            "waiting": sql("SELECT count(*) FROM spike_event_outbox")[0][0],
        }
    )


def burst(variant, number):
    """Send `number` events as fast as 8 clients can and say how many pages answered 200 (kill tests)."""

    def one(_):
        try:
            return Shopper().get("/spike/event", Variant=variant, Run=ARGS.label)[0] == 200
        except (OSError, http.client.HTTPException):
            return False

    with ThreadPoolExecutor(8) as pool:
        answered = sum(pool.map(one, range(number)))
    emit({"kind": "burst", "variant": variant, "answered_200": answered})


def mixed():
    """Good, refused (400) and already stored (409) events in one bulk, sent by the outbox job."""
    run = uuid.uuid4().hex
    ids = [str(uuid.uuid4()) for _ in range(3)]
    stamp = datetime.now().astimezone().isoformat(timespec="milliseconds")

    def row(event_id, kind):
        return json.dumps(
            {
                "@timestamp": stamp,
                "event": {"id": event_id, "type": kind},
                "source": "shop",
                "traffic": "probe",
                "labels": {"run_id": run},
                "session": {"id": "0" * 64},
            }
        )

    insert = (
        "INSERT INTO spike_event_outbox (event_id, payload, attempts, next_attempt_at)"
        " VALUES (%s, %s, 0, now() at time zone 'UTC')"
    )
    for batch in ([(ids[0], "probe")], [(ids[0], "probe"), (ids[1], "nonsense"), (ids[2], "probe")]):
        with psycopg2.connect(host="spike-db", user="odoo", dbname="shop") as db, db.cursor() as cr:
            for event_id, kind in batch:
                cr.execute(insert, (event_id, row(event_id, kind)))
        Shopper().get("/spike/event", Variant="A1", Run="mixed-trigger")
        time.sleep(6)
    body = es("POST", f"/{STREAM}/_search", {"size": 9, "query": {"term": {"labels.run_id": run}}})[1]
    stored = sorted(h["_id"] for h in body["hits"]["hits"])
    left = sql("SELECT count(*) FROM spike_event_outbox WHERE event_id = ANY(%s)", [ids])[0][0]
    emit(
        {"kind": "mixed", "stored": len(stored), "expected": stored == sorted([ids[0], ids[2]]), "left": left}
    )


def concurrent(variants, rounds=5, clients=4):
    """Search pages from several shoppers at once: waits and transaction conflicts show up here."""
    searches, _p = pages()
    rng = random.Random(SEED)
    shoppers = [Shopper() for _ in range(clients)]
    for shopper in shoppers:
        for path in searches:
            shopper.get(path)
    data, bad = {v: [] for v in variants}, {v: 0 for v in variants}
    for _ in range(rounds):
        order = variants[:]
        rng.shuffle(order)
        for variant in order:

            def client(shopper, variant=variant):
                for path in searches:
                    status, _b, spent, _a = shopper.get(path, Variant=variant.replace("0b", "0"), Run="conc")
                    data[variant].append(round(spent, 2))
                    bad[variant] += status != 200

            with ThreadPoolExecutor(clients) as pool:
                list(pool.map(client, shoppers))
            time.sleep(2)
    for v in variants:
        emit(
            {
                "kind": "concurrent",
                "variant": v,
                "n": len(data[v]),
                "bad": bad[v],
                "p50_ms": quantile(data[v], 0.5),
                "p95_ms": quantile(data[v], 0.95),
                "max_ms": max(data[v]),
                "raw": data[v],
            }
        )


def die(variants):
    """The process dies between the request's commit and the next step (needs workers)."""
    for variant in variants:
        run = uuid.uuid4().hex
        answers = []
        for _ in range(5):
            try:
                answers.append(Shopper().get("/spike/event", Variant=variant, Fault="die", Run=run)[0])
            except (OSError, http.client.HTTPException) as error:
                answers.append(type(error).__name__)
            time.sleep(3)
        time.sleep(70)
        body = es("POST", f"/{STREAM}/_search", {"size": 0, "query": {"term": {"labels.run_id": run}}})[1]
        emit(
            {"kind": "die", "variant": variant, "answers": answers, "stored": body["hits"]["total"]["value"]}
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("what")
    parser.add_argument("--sha", default="uncommitted")
    parser.add_argument("--label", default="")
    parser.add_argument("--variants", default="A1,A2,B,C")
    parser.add_argument("--rates", default="1,10")
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--how", default="refuse")
    parser.add_argument("--path", default="/spike/event")
    ARGS = parser.parse_args()
    chosen = ARGS.variants.split(",")
    if ARGS.what == "delay":
        for rate in ARGS.rates.split(","):
            for name in chosen:
                delay(name, float(rate), ARGS.count, path=ARGS.path)
    elif ARGS.what == "latency":
        latency(chosen, ARGS.rounds)
    elif ARGS.what == "outage":
        outage(chosen, ARGS.how)
    elif ARGS.what == "outage_pages":
        outage_pages(chosen, ARGS.how)
    elif ARGS.what == "burst":
        burst(chosen[0], ARGS.count)
    elif ARGS.what in ("faults", "locked", "busy", "concurrent", "die"):
        globals()[ARGS.what](chosen)
    elif ARGS.what == "mixed":
        mixed()
    elif ARGS.what == "mode":
        mode(ARGS.how)
    else:
        count()
