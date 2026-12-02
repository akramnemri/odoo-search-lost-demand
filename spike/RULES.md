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

## Round 2 (supervisor: "1, second round", 2026-12-02), written before its first measured run
Round 1 (daad730, 9f0a376) ended with no option passing. This round was designed AFTER seeing round 1's results.
- `D`: outbox row in the request's transaction (like A2); a background thread, one per process, wakes the job at most
  once per second, with up to 5 tries; if the process dies, the every-minute job sends the rows.
- Gates, limits, seed, rounds and statistics as in round 1, with 0 and 4 workers. Only D can be chosen; A2 and M are
  measured again for reference (M: is the cost the row or the wake-up?), their round 1 verdicts stand.
- D passes every gate with 0 and 4 workers: it is chosen. It fails any gate: no further option, report and stop.
- Not a gate, reported: D loses its event on a read-only route, as A2 (option A2's RO result stands for it).
- Wiring check before the rules' first measured run: one page answers and its event arrives.

## Round 2, repeat of the 4-worker latency (supervisor: "1, repeat latency", 2026-12-02)
Written AFTER seeing round 2: with 4 workers D failed the median limit (search, upper end 24.3 ms) while the A/A
control's own upper end was 15.1 ms, above the 10 ms limit, so that run could not separate 0 from 10 ms.
- The same latency test is run once more, same options (0, 0b, A2, M, D), seed, rounds and statistics, 4 workers.
- The repeat replaces the earlier 4-worker latency result for D; both are reported.
- If the repeat's A/A median upper end is again above 10 ms, the median part is "not decidable" and D is NOT chosen.
- Otherwise D passes the added-time gate with 4 workers only if the repeat meets the round 1 limits (p95 part as
  before, including its "not decidable" rule). No further repeat.

## Design of the runs
- Delay: `/spike/event`, a light route (rate 10/s of full pages would measure the pages); both times come from
  containers of one machine (one kernel clock); polled every 100 ms
- Added time: blocks of 10 search and 10 product pages with one option, options in random order in each round,
  2 s between blocks, so a flush is paid by the option that caused it; 30 rounds = 300 pairs per page type
- Numbers are observations, not report figures. One laptop, other containers running.
