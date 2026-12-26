# ADR-010 — Lost-demand job in Odoo; purchase documents only as drafts

- Status: Accepted
- Date: 2026-10-28
- Source: `docs/ai/01_ARCHITECTURE.md` §3

## Context
FR8/FR9: detect lost demand and act on it, while the buyer stays in control.

## Decision
An Odoo scheduled action reads Elasticsearch aggregations and stores results as Odoo records (runs, signals,
proposals). Purchase documents are created only as drafts and need buyer approval.

**Thresholds (2026-12-24, supervisor):** the defaults of `04` §8.2 stay in use until campaign D1 (Task 8.0g). The values are
then chosen by the rule of protocol v1.3 §5.3, approved at the freeze (Task 8.1) and recorded here.

**Thresholds frozen (2026-12-25, supervisor: "Approve, freeze with 15"; Task 8.1, tag `m8-freeze`):** *a* = 2, *b* = 3, *r* = 0.5, *c* = 15 (before: 3, 5,
0.6, 10). Campaign D1, `shoppers-detection-20261225T150504Z`; whole grid in `results/summary/detection-hidden-dev-traffic-1.md`.
- *a*, *b*, *r*: best F1 of the 18 combinations. Each is the lowest value of the grid, so a lower one might score better; the
  grid was fixed before D1 and is not extended.
- *c*: **no evidence**. F1 is 0 at 5, 10 and 15, because 2 of the 1,828 products of the out-of-stock set had any demand (the search shows
  in-stock products first). The tie rule of the protocol gives the highest value.

## Consequences
Auditable runs; nothing is ordered automatically.

## Revisit when
—
