# Proposed report outline, with the material for each chapter

A proposal to make writing easier, not a decision: the structure, length and language of the report are the
supervisor's and the academic supervisor's call (`CLAUDE.md`, human-only actions). Each chapter lists where its
material already is.

| # | Chapter | Material in the repository |
|---|---|---|
| 1 | Introduction: lost demand in small online shops; the question (can search logs drive restocking?) | `docs/sources/project-specification.pdf`; `01_ARCHITECTURE.md` §1; shop owners' needs from public posts (E6 study, Task 11.2; the interviews were cancelled 2026-12-11) |
| 2 | Background: ERP (Odoo), search engines (Elasticsearch, BM25, analyzers, synonyms), event data | `docs/report/notes/baseline-search.md` (how Odoo 19 search works, with code references); `04` §5–6 |
| 3 | Requirements (FR1–FR13) and constraints (one laptop, zero budget, Basic license, no personal data) | specification; `CLAUDE.md`; `docs/setup/VERSIONS.md` feature-license table |
| 4 | Architecture: one Odoo module, Elasticsearch + Kibana, Python tools, Docker Compose | `01_ARCHITECTURE.md`; ADR-001…019; `docs/report/kit/figures.md` |
| 5 | Implementation in Odoo: extension by inheritance, never by editing the core | `docs/report/kit/odoo-overrides.md` (every override with Odoo's original and our addition); module `README.md` |
| 6 | Data: Amazon ESCI (real queries, human labels), labelled-synthetic shop data, REES46 events | `results/summary/esci-profile.md`, `slice-report.md`, `enrichment-report.md`; ADR-012; `docs/report/notes/M2.md` |
| 7 | Search: product index, sync within a minute (FR1), Elasticsearch search with fallback (FR2–FR3) | `docs/report/kit/odoo-overrides.md`; `figures.md` D1–D3; `results/summary/freshness-products.md`; `odoo-overrides.md` Task 3.3 (search override, fallback), `figures.md` D4, `engineering-log.md` 3.3; Tasks 3.4–3.7, milestone note `docs/report/notes/M3.md` |
| 8 | Events and dashboards (FR6–FR7) | milestone note `docs/report/notes/M4.md` (built, choices, results, gate); event schema and rules: `04` §7, ADR-009, `elastic/events/`, `figures.md` D5, `engineering-log.md` 4.1; event pipeline: ADR-008, `docs/report/notes/spike-4.2-event-pipeline.md` (options, faults, a negative result: no option met every pre-registered limit), `figures.md` D6, `odoo-overrides.md` 4.2; search and click events (Task 4.3): `odoo-overrides.md` 4.3, `01` §9 (privacy: session hash, masks; traffic tagging; accepted limits: forged `sid`, session change at login, one event per page view), `engineering-log.md` 4.3, `figures.md` S4.3–S4.4; cart and purchase events (Task 4.4): `odoo-overrides.md` 4.4 (cart routes, reorder, `action_confirm`), `01` §9 (session stored on the order, one purchase per line, what is not counted), `engineering-log.md` 4.4, `figures.md` S4.5–S4.6; dashboards (Task 4.5): `04` §10, `kibana/dashboards.ndjson`, `kibana/README.md`, `engineering-log.md` 4.5 (funnel without order, empty intervals), `figures.md` S4.7–S4.12; dashboards upgrade (Task 4.8): overview with sections, tiles, gauges against display targets, ordered Vega funnel next to the Lens one, Canvas wall screen, dashboards as code: `04` §10, `tools/shoptools/kibana_dashboards.py`, `kibana/README.md`, M4 note addendum, `engineering-log.md` 4.8, `figures.md` S4.13–S4.16; event freshness (Task 4.6): `results/summary/freshness-events.md`, `04` §11.4 (as built: one clock, upper bound), `engineering-log.md` 4.6 (a negative result: a few events miss the wake-up and wait about 1 minute or more); the rest of M4 to come |
| 9 | Lost-demand detection and restocking (FR8–FR10) | M6 (to come); protocol v1.1 hidden sets |
| 10 | Evaluation protocol and results (NDCG, detection recall, speed, freshness, volume, usefulness) | `docs/evaluation/protocol.md` (tagged before any result; v1.2 changed E6 to a public-sources study, "Changes" gives the reason); `docs/report/kit/results-index.md`; harness `tools/shoptools/eval/ndcg.py` + `metrics.py` (hand-checked tests), dev table `results/summary/ndcg-dev-both.md`; tuning: `docs/evaluation/experiments.md` (pre-registered method, interpretation), `results/summary/tuning-dev.md`, ADR-020; synonyms: ADR-021, `docs/evaluation/experiments.md` (Task 3.6 section), the before/after tables |
| 11 | Engineering: quality gate, tests, CI, reproducibility; problems met and lessons | `docs/ai/03_GIT_TESTING_PIPELINE.md`; `docs/report/kit/engineering-log.md`; milestone notes |
| 12 | Limits, threats to validity, future work | synthetic prices/stock; ESCI judged-only catalog; laptop-scale measurements; negative results as found |
| 13 | Conclusion | — |

Appendices worth keeping in mind: the evaluation protocol, the version table, the override list, the run
metadata format (`04` §12).
