# ADR-008 — Event pipeline: outbox row in the request, job woken by a background thread

- Status: Accepted (supervisor, 2026-12-02, after the Task 4.2 spike; a decision outside the spike's pre-registered
  rules, see "Decision")
- Date: 2026-10-28 (proposed), 2026-12-02 (decided)
- Source: `docs/ai/01_ARCHITECTURE.md` §3, §9; spike conclusion `docs/report/notes/spike-4.2-event-pipeline.md`;
  spike code and rules on branch `spike/event-pipeline` (never merged)

## Context
FR6 and the freshness target (event searchable < 10 s), without ever blocking or breaking a shopper request, without
losing events, and with no event stored twice (`_id` = `event.id`, ADR-009).

## Options compared (Task 4.2)
A1 outbox row + job trigger inside the request; A2 outbox row, trigger after the commit in a short cursor; B row and
trigger in a short separate cursor after the commit; C memory buffer and a sender thread per process; D (round 2)
outbox row in the request, the job woken by a background thread. Controls: every-minute job only, unprotected write.

## Decision
**D.** The request writes the event as a row of `lost_demand.event.outbox` in its own transaction (pre-commit, inside a
savepoint, errors caught and counted, never raised). After the commit, one thread per Odoo process wakes the flush job
(`ir.cron._trigger()` in a short separate cursor, only if no trigger waits), at most once per second, with a few
tries. The job sends the rows in bulk (`create`, `_id` = `event.id`, `require_data_stream`), deletes the settled ones
(201, 409, 400: final, never retried) and retries 429 and 5xx later. If no wake-up comes, its every-minute run sends
the rows.

No option met every limit fixed before measuring (`spike/RULES.md`). D met all but one: with 4 workers, the upper end
of the 95 % interval of the added search time was 10.19 ms against a limit of 10 ms (best estimate 3.5 ms; writing
the row alone measured the same). A1, A2 and B added about 12–19 ms (the wake-up inside the request); B also lost
events (process ending after the commit, transaction conflicts with 4 workers); C lost every waiting event when a
process ended. The supervisor chose D on these results.

## Consequences
- An event exists only if the request commits: no order, no purchase event; a page that fails after logging leaves
  no event. A process that dies after the commit loses nothing (the row is committed).
- Elasticsearch down, hanging or unknown: events wait in the outbox and arrive after recovery (2-minute stop of the
  real Elasticsearch: all 300 test events arrived, none twice). Retention limit as in `01` §9.
- If the outbox table is missing or locked, the page still answers and that event is lost (logged, counted).
- Delay: about 2 s p95 in normal running. Both job workers busy with other long jobs: up to about 40 s. Jobs must
  stay short (`_commit_progress`) so they do not hold events back.
- Read-only routes cannot write the row: events are logged only on read/write routes (Odoo's shop and product
  routes are; a read-only cursor exists only with a replica database or in tests).
- A duplicate is still possible across a rollover of the event stream (ADR-009, not tested).
- Note 2026-12-04 (wake-up fix, after Task 4.6; the decision is unchanged): the Docker host's clock steps
  back by up to about 1 s, about every 30 s. A wake-up trigger dated `now` could then be in the future for
  Odoo's cron thread (which then waits for its 60 s poll), and a row written just before a step was not due
  for the run it woke: about 2 % of events waited about 56–89 s. Triggers are now dated 5 s early and the job
  takes rows due up to 5 s ahead (`CLOCK_SLACK_SECONDS`, `models/event_outbox.py`).

## Revisit when
The added time must be proven under 10 ms with several workers (more pairs, a quieter machine), or a read-only route
must log events.
