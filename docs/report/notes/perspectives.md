# Perspectives: what is done, what is left (after M7)

Written 2026-12-17 at the `m7-replay` release, for the report's "Limits and future work" chapter and for the
presentations. Source of the plan: `docs/ai/05_ROADMAP.md` (M8–M11). Efforts are rough, from the pace of M1–M7.

## Done (M0–M7)

| Side | What works | Milestones |
|---|---|---|
| ERP (Odoo 19) | One module, by inheritance only: shop search on Elasticsearch with a fallback to Odoo's own; event capture; an hourly lost-demand job; restock proposals that become **draft** RFQs for the buyer; a basic "customers asked for" list; the whole loop timed end to end (`shop scenario full-loop`) | M1–M3, M6 |
| Big Data (Elasticsearch, Kibana) | Product index synced within a minute; one strict event schema for every source; live dashboards 0–7; 10.2 million replayed REES46 events stored and browsable; virtual shoppers (Locust) replaying real ESCI queries | M3–M5, M7 |
| Engineering | One `uv run shop` CLI, a doctor, snapshots, a regression gate per milestone, CI on Ubuntu and Windows, recorded runs (`results/`) | M0–M7 |

## Left, in order

### M8 — Evaluation campaign (Must; about 3–5 working days)

What it adds: the **final, measured results** of the report, each from a recorded run:

1. **Freeze** the configuration (tuned search, detection thresholds, shopper model) and versions; the protocol's
   final version approved by the supervisor (8.1). The detection thresholds decision (ADR-010) is still open.
2. **Search quality** on the held-out test queries, run once: NDCG@10 of Odoo's search, plain and tuned
   Elasticsearch, with confidence intervals and the worst queries (8.2).
3. **Lost-demand detection**: hide catalog products, let virtual shoppers look for them, count how many the job
   flags (target ≥ 80 %), with misses explained (8.3).
4. **Speed**: page p95 < 1 s and Elasticsearch p95 < 100 ms under load, three repetitions (8.4).
5. **Freshness and volume**: event < 10 s, product change < 60 s; ≥ 10M events (done in 7.4) and dashboards
   loading in < 5 s over 30 days of data (8.5).
6. **Results report** `docs/evaluation/results.md` and a scope review: decide whether M9 and M10 still fit (8.6).

Missing without it: the report has only dev-set and informal numbers (`docs/report/kit/results-index.md`); the
claims "tuned search beats Odoo's" and "the loop finds lost demand" are not yet proven on held-out data.

### M9 — Shop extras (Should; about 3–4 days) — mostly ERP

- **Autocomplete** (FR4): suggestions from past successful searches, under 100 ms, Odoo's suggestions as fallback.
- **Filters and facets** (FR5): category, brand, price, in stock, with counts, inside Odoo's shop filters.
- **Full "customers asked for" list** (FR10): counts, trend, candidate products, actions (add a synonym, publish,
  create a product, ignore).

Missing without it: the shop searches well but looks like Odoo's default page; the buyer's list is the basic M6
version.

### M10 — Semantic search (Could; about 3 days) — Big Data

> **Dropped** at the M8 scope review (supervisor, 2026-12-26); future work. Reason: `docs/evaluation/results.md` §8.

An embedding model on CPU beside keyword search, fused client-side (the Basic license has no RRF), compared on the
same protocol as an addendum. Can be cut without harm to the core claims.

### M11 — Pilot, report, presentation (Must; about 4–6 days)

- **Fresh-machine test** (11.1): a stranger sets the project up from the README alone.
- **Usefulness study from public sources** (E6, 11.2): shop owners' needs from public posts, coded, compared with
  3–4 commercial tools, and a walkthrough of each need on the demo data.
- **Final report** (11.3), **slides, demo script and backup video** (11.4), **release `v1.0`** (11.5).

## For the demos and the video (to plan)

The project is presented twice (supervisor, 2026-12-17): Big Data on Saturday 2026-12-19, ERP on Saturday
2026-12-26. One demo video puts Big Data in front, with the ERP side in support.

- **Big Data cut**: the event schema and pipeline, Kibana dashboards 0–7 with live virtual shoppers, the REES46
  replay (speed, stop and resume, 10.2M events), the search quality and speed figures.
- **ERP cut**: the module and its inheritance points (`docs/report/kit/odoo-overrides.md`), the shop search with
  fallback, the restock loop from a zero-result search to a received purchase order (`shop scenario full-loop`).
- **Fuller history on the dashboards** (idea, not decided): a replay "backfill" option that places 2019 at a past
  date (speed 1 or slower), so dashboards show weeks of realistic daily patterns instead of one compressed hour.
  It needs rows not yet replayed (Oct 9–31: about 32M events, about 10 GB, 4–5 h on this laptop) or the deletion
  of the current 10M (the supervisor's explicit decision). Stored events are never edited.
- The replayed events of 2026-12-17 leave the "last 30 days" view around mid-January 2027: record the video before,
  or use a fixed time range.
