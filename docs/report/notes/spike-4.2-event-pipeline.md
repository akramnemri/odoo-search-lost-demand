# Task 4.2 [SPIKE] — how Odoo sends events to Elasticsearch (conclusion)

Date: 2026-12-01 → 2026-12-02. Supervisor: "Go + D5", then "1, second round", "1, repeat latency", "1, choose D".
Code and rules: branch `spike/event-pipeline` (never merged), `spike/RULES.md`. Every number below is an
**observation** (one laptop, other containers running, a copy of the shop): not a report figure. The report's
freshness number comes from Task 4.6.

## The question
How does Odoo send shop events to Elasticsearch without slowing or breaking a shopper's request, without losing
events, and with an event searchable within 10 s?

## Decision
**Option D** (supervisor's decision, 2026-12-02, *outside* the rules fixed before measuring, see below):
the request writes the event as a row of an outbox table **in its own transaction**; after the commit, one
background thread per Odoo process wakes the flush job (`ir.cron._trigger()` in a short separate cursor), at most
once per second, with up to 5 tries; the job sends the rows in bulk (`create`, `_id` = `event.id`) and deletes
them. If nothing wakes the job, its every-minute run sends the rows.

**No option met every limit fixed before measuring.** D missed one: with 4 workers, the upper end of the 95 %
interval of the added search time was 10.19 ms, the limit 10 ms. ADR-008 records this.

## Options compared
| | What happens in the shopper's request | After the commit |
|---|---|---|
| A1 | outbox row + `ir.cron._trigger()` (pre-commit, savepoint) | — |
| A2 | outbox row (pre-commit, savepoint) | a short cursor triggers the job unless a trigger waits |
| B | — | a short cursor writes the row and triggers the job |
| C | — | the event goes into a memory buffer; one sender thread per process |
| D | outbox row (pre-commit, savepoint) | a background thread triggers the job (at most once per second) |
| M (control) | outbox row | nothing: the every-minute job only |
| NAIVE (control) | direct write, no protection | — |

## How it was measured
- A copy of `shop` (read-only `pg_dump`) in its own PostgreSQL and Odoo (`spike/compose.yaml`, project `ldspike`):
  the real Odoo runs the jobs of every database it owns, so it would have taken the copy's triggers. Events went
  to `shop-events-test-spike42-main` through a small proxy that can refuse, hang or disappear; the real Elasticsearch
  was stopped once, at the end (D5).
- Delay: `@timestamp` to searchable, both times from containers of one machine, polled every 100 ms; 200 events at
  1/s and 10/s on a light route.
- Added time: search and product pages, blocks of 10 per option in random order, 30 rounds (300 pairs per page
  type), paired with option 0; cluster bootstrap by round (seed 42, 2000 draws); an A/A control (`0b`) measures the
  noise. Limits: upper end of the median difference <= 10 ms; of the p95 difference <= 25 ms, "not decidable" if the
  A/A control's own upper end exceeds 25 ms.
- Faults: outbox table missing or locked, page error after logging, serialization retry, refused event, Elasticsearch
  refusing, hanging (20 s) or unknown name, Odoo killed with 40 events waiting, process ending right after the commit,
  both job workers busy, read-only route, a 400 and a 409 in one bulk.
- Runs: round 1 at `daad730` (0 workers) and `9f0a376` (4 workers, and "busy" with 0 workers), round 2 at
  `15d576d`, the 4-worker repeat at `59864f0`, D5 at `15a5020`. Raw lines: `local/spike42/runs-all.jsonl` (not
  in git), produced by `spike/run.sh`, `run2.sh`, `run3.sh`, `d5.sh`.

## Results (observations)

Added time, median difference in ms (upper end of the 95 % interval), search / product:

| Option | Round 1, 0 workers | Round 1, 4 workers | Round 2, 0 workers | Round 2 repeat, 4 workers |
|---|---|---|---|---|
| A/A control | 0.2 (3.4) / 1.5 (3.5) | −0.3 (2.3) / 0.5 (2.1) | −0.1 (1.9) / 1.2 (2.3) | 0.6 (4.6) / −1.1 (1.8) |
| A1 | 16.9 (20.6) / 16.2 (18.0) | 14.9 (18.2) / 10.7 (12.8) | — | — |
| A2 | 17.8 (20.7) / 16.8 (18.4) | 15.8 (17.9) / 12.4 (14.1) | 17.7 (19.7) / 17.9 (19.2) | 19.0 (28.1) / 11.8 (16.2) |
| B | 16.2 (20.2) / 18.2 (19.7) | 15.7 (18.6) / 12.6 (13.9) | — | — |
| C | 0.0 (3.2) / −0.4 (1.3) | −1.6 (1.3) / −1.2 (0.1) | — | — |
| M | — | — | 4.4 (6.5) / 0.8 (2.0) | 3.9 (12.1) / 0.6 (5.3) |
| **D** | — | — | **3.0 (5.6) / 1.6 (2.9)** | **3.5 (10.2) / −0.4 (3.0)** |

The p95 part: round 1, C failed it with 4 workers (search, upper end 48.2 ms, A/A 21.0 ms); every round 2 p95 is
"not decidable" (A/A upper end 44 to 1409 ms). The first 4-worker run of round 2 was too noisy to decide (A/A
median upper end 15.1 ms, above the limit itself; D 24.3 ms): it was repeated once, under a rule written before the
repeat (`spike/RULES.md`), and the repeat decides.

Other checks:

| Check | A1 | A2 | B | C | D |
|---|---|---|---|---|---|
| Delay p95, 0 workers, 10/s and 1/s (limit 10 s) | 1.1, 1.1 s | 1.1, 1.1 s | 1.1, 1.1 s | 1.3, 1.4 s | 1.8, 2.0 s |
| Delay p95, 4 workers, 10/s and 1/s | 3.4, 1.2 s | 1.1, 1.2 s | 6.2, 1.2 s (199 of 200) | 1.5, 1.4 s | 2.0, 2.0 s |
| Pages failing because of logging (all faults, outages) | none | none | none | none | none |
| Outbox missing or locked | page fine, event lost | page fine, event lost | page fine, event lost | not concerned | page fine, event lost |
| Elasticsearch refusing, hanging, unknown name | nothing lost | nothing lost | nothing lost | nothing lost | nothing lost |
| Odoo killed, 40 events waiting (0 and 4 workers) | 40 kept | 40 kept | 40 kept | **0 kept** | 40 kept |
| Process ends right after the commit (4 workers, 5 events) | 5 kept | 5 kept | **0 kept** | **0 kept** | 5 kept |
| Both job workers busy (45 s blocker jobs) | up to 42 s | up to 42 s | up to 42 s | 1.4 s | up to 42 s |
| Read-only route (`--dev=replica`) | not run | **0 of 10** | 10 of 10 | 10 of 10 | not run (writes like A2) |
| Transaction conflicts with 4 workers | none seen | wake-ups failed, events arrived | **9 events lost** | none | none |

- No event was stored twice. Elasticsearch refused repeats (409) during the hanging tests: a timed-out bulk had been
  stored after all; the retry was refused, as designed. A bulk with one good event, one 400 and one 409 left nothing
  behind and stored only the good event.
- Control M: every-minute job only, delay p95 54 s (0 workers) and 59 s (4 workers): fails the delay, as expected.
  NAIVE: the page fails (500 or a 10 s timeout) when the table is missing or locked, as expected.
- D5, the real Elasticsearch stopped for 2 minutes (02:32:05 → 02:34:18; healthy again 72 s after its start):
  300 events of option D, all searchable afterwards, none twice; p95 196 s from event to searchable. The real
  stream `shop-events` held 2 events before and after.

## What the results say (interpretation)
- The cost of A1, A2 and B (about 12–19 ms per page) is the wake-up inside the request, not the outbox row:
  writing the row only (M) costs about as much as D.
- With 4 workers, even M (the row alone) has an upper end above 10 ms on search: on this laptop, any design that
  writes the event durably in the request may not prove that limit with 300 pairs. Only C, the memory buffer, did,
  and C loses events when a process ends.
- B, the separate cursor, is unsafe twice: it loses events when the process ends after the commit, and it lost
  events in transaction conflicts with 4 workers.
- Events on read-only routes are lost by any option that writes in the request's cursor (A2 measured). Odoo uses a
  read-only cursor only with a replica database or `--dev=replica`/tests (`orm/registry.py:258`); the shop routes we
  log (`/shop`, `/shop/<product>`) are read/write by default.

## Limits of this spike
- One laptop; a copy of the shop; the light route `/spike/event` for the delay. The rollover window of the event
  stream was not tested (needs `elastic`). Purchases were simulated (page error after logging, process ending after
  the commit), not real orders. A1 and D were not run on the read-only route.
- The second round and the repeat rule were designed after seeing earlier results; the choice of D is the
  supervisor's, outside the pre-registered rules.

## Odoo 19 source read (`.odoo-src/odoo/`)
- `http.py` `Request._serve_db` (2267): a read-only cursor only if the route is read-only and one is available;
  `ReadOnlySqlTransaction` makes Odoo retry the request with a read/write cursor
- `service/model.py` `retrying` (160): up to 5 tries on serialization failures, `env.cr.flush()` (190) and
  `env.cr.commit()` (239), which runs the post-commit callbacks before the response is sent
- `orm/registry.py` `Registry.cursor` (1193); read-only pool only with `db_replica_host`, tests or `--dev=replica` (258)
- `sql_db.py` `Savepoint` (87), `BaseCursor.flush` (176), `commit` (207, 560), `savepoint` (217)
- `addons/base/models/ir_cron.py`: `_trigger` (735), `_trigger_list` (764), `_notifydb` (794, a connection to the
  `postgres` database after the commit), `_process_jobs_loop` (216), `_acquire_one_job` (308, `FOR NO KEY UPDATE
  SKIP LOCKED`), `_process_job` (399, `_clear_schedule` at 429 before the job runs), `_clear_schedule` (625),
  `_reschedule_asap` (660), `_commit_progress` (846); `ODOO_NOTIFY_CRON_CHANGES` (138)
- `service/server.py`: `SLEEP_INTERVAL = 60` (68), `cron_database_list` (99), `cron_thread` (542), `WorkerCron`
  (1410); 2 job threads by default
- `addons/website_sale/controllers/main.py` `shop` (285) and `product` (559): read/write routes by default;
  `controllers/variant.py` (14) is read-only
