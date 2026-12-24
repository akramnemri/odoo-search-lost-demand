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

## Consequences
Auditable runs; nothing is ordered automatically.

## Revisit when
—
