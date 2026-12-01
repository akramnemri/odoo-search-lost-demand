# Spike 4.2 — rules fixed before measuring (supervisor: "Go + D5", 2026-12-01)

Committed before the first measured run. Wiring checks (does a page answer, does an event arrive) came first.

## Options (header `X-Spike-Variant`)
- `0` no logging; `0b` the same again (noise control, A/A)
- `A1` outbox row + `ir.cron._trigger()` in the request's transaction (pre-commit, savepoint, caught)
- `A2` outbox row in the request's transaction; after the commit, a short cursor triggers the job unless a
  trigger already waits
- `B` outbox row and trigger in a short separate cursor, after the request's commit
- `C` memory buffer after the request's commit, one sender thread per process (every 0.5 s)
- `M` control: outbox row, no trigger (every-minute job only); expected to fail the delay
- `NAIVE` control for faults: direct write, no protection; expected to break the page

## Gates (all must pass)
1. Delay, `@timestamp` to searchable, p95 < 10 s: at 1/s and 10/s, 200 events, with 0 and 4 workers
2. No page fails because of logging (outbox missing or locked, Elasticsearch refusing, hanging, unknown name)
3. Nothing lost in an Elasticsearch outage; `event.id` never stored twice
4. Added request time, upper end of the 95 % interval (cluster bootstrap by round, seed 42, 2000 draws):
   median of the paired differences <= 10 ms, difference of the p95s <= 25 ms. If the A/A control's own upper
   end exceeds 25 ms for the p95, that part is "not decidable here" and the median decides alone.
   During an outage: compared with option 0 in the same outage
5. Purchases: no order means no event; a kill after the commit loses nothing

Additions made after the wiring check, still before measuring: `die` (process ends right after the commit),
`mixed` (400 and 409 in one bulk), `concurrent` (4 shoppers at once, looks for transaction conflicts in Odoo's log).

## Choice
The simplest option that passes: A1, then A2 (if A1 is too slow), then B (if A slows or breaks pages, or for
read-only routes only), then C (only if A and B fail; never for purchases). A mix is allowed. None passes:
report and stop.

## Design of the runs
- Delay: `/spike/event`, a light route (rate 10/s of full pages would measure the pages); both times come from
  containers of one machine (one kernel clock); polled every 100 ms
- Added time: blocks of 10 search and 10 product pages with one option, options in random order in each round,
  2 s between blocks, so a flush is paid by the option that caused it; 30 rounds = 300 pairs per page type
- Numbers are observations, not report figures. One laptop, other containers running.
