# ADR-009 — One canonical event schema for every source

- Status: Accepted
- Date: 2026-10-28
- Source: `docs/ai/01_ARCHITECTURE.md` §3

## Context
Shop traffic, virtual shoppers and the REES46 replay must feed the same dashboards and analyses.

## Decision
One data stream (`shop-events`) with a strict mapping (`docs/ai/04_DATA_SEARCH_EVALUATION.md` §7).
The `source` and `traffic` fields separate the origins.

## Implementation (Task 4.1, 2026-12-01; supervisor: "Go, A and B")
- A strict mapping refuses unknown fields but accepts missing ones. The final pipeline `shop-events-ingest` (a request
  cannot skip it) refuses an event without an always-required field, with an unknown type, source or traffic value, or
  whose `_id` is not `event.id`. Rules for one event type stay in the code that builds the event: REES46 purchases have
  no order number
- The checks are scripts: Elasticsearch answers 400 for them and 500 for a `fail` processor (measured on 9.5.5), and a
  sender retries a 500
- The failure store is off in the template: with it, a refused event would be kept aside instead of refused
- Rollover at 10 GB or 90 days, no delete phase
- Both users may read and add events, never change or delete them; nobody can create `shop-events` by writing to it

## Consequences
Unknown fields and incomplete events fail loudly; filters on `source` and `traffic` keep analyses clean.

## Revisit when
—
