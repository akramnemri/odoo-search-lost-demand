# Results index

Every result the report may cite, and where it comes from. The numbers themselves live in the generated files
(never retyped here). A result is citable only if its file names a run folder and a git commit; a run on
uncommitted code is marked `-dirty` and is not citable.

| Result | Requirement / protocol | Command | Generated file | Run folder (local) | State |
|---|---|---|---|---|---|
| ESCI profile (queries, judgments) | data, protocol §2 | `uv run shop data profile esci` | `results/summary/esci-profile.md` | — | done (M2) |
| Catalog slice and query sets | protocol §3 | `uv run shop data build-slice` | `results/summary/slice-report.md` | — | done (M2) |
| Synthetic enrichment (prices, stock, categories, vendors; hidden sets) | protocol v1.1 | `uv run shop data build-slice` | `results/summary/enrichment-report.md` | — | done (M2) |
| Catalog import into Odoo (timings, counts) | Task 2.4 | `uv run shop import catalog` | `results/summary/catalog-import.md` | — | done (M2) |
| Baseline: Odoo's native search on dev queries (zero-result rate, exact on page 1) | 04 §11.1 context | `uv run shop eval baseline-search` | `results/summary/baseline-search.md` | `results/baseline-search-*` | done (M2), reproduced 2026-11-19 |
| Product change → searchable delay (p50/p95/max) | FR1, 04 §11.4 | `uv run shop probe products --count 30` | `results/summary/freshness-products.md` | `results/probe-products-*` | first run 2026-11-20 (Task 3.2, index level; shop-page level after Task 3.3) |
| Full rebuild time (19,869 products) | FR1, 01 §8 | `uv run shop index rebuild` | printed + `local/logs/index-rebuild.log` | — | recorded in STATUS (17–28 s); not a protocol result |
| NDCG@10 for `odoo`, `es_plain`, `es_tuned`, `es_tuned_stock` (dev: tuning baseline, `es_tuned` v0 untuned), paired differences, http/direct consistency | 04 §11.1, protocol §6 | `uv run shop eval ndcg --engine all --mode both` | `results/summary/ndcg-dev-both.md` | `results/ndcg-dev-both-*` | dev baseline 2026-11-21 (Task 3.4), reproduced by a second run (identical rows); the reported numbers are the test-set run of Task 8.2 |
| Relevance tuning: 14 pre-registered experiments, Δ NDCG@10 vs parent on dev and dev-typo, decisions by rule | 04 §6, protocol §6 (dev only) | `uv run shop eval tune <variant>`; `--table` | `results/summary/tuning-dev.md` | `results/tune-*` | done 2026-11-27 (Task 3.5); method and interpretation in `docs/evaluation/experiments.md`, choice in ADR-020 |
| Starting synonym list: dev and dev-typo NDCG@10 before vs after (paired) | protocol §3 (synonyms), 04 §6 | `uv run shop eval ndcg --mode direct --set dev|dev-typo --compare-to <before>` | `results/summary/ndcg-dev-direct.md`, `results/summary/ndcg-dev-typo-direct.md` (comparison sections) | before: `results/ndcg-dev-direct-20261127T045354Z`, `results/ndcg-dev-typo-direct-20261127T045452Z`; after: `results/ndcg-dev-direct-20261128T224832Z`, `results/ndcg-dev-typo-direct-20261128T224943Z` (regenerated in Task 3.7; first measured by `...T204514Z`, `...T204555Z`) | done 2026-11-28 (Task 3.6, tiers; replaces the 2026-11-27 measurement of the removed bonus); acceptance rule written before the runs, design explored on dev (`docs/evaluation/experiments.md`); ADR-021 |
| Hidden-product detection recall | 04 §11.2 | M6 | — | — | planned |
| Search page p95, ES `took` p95 | 04 §11.3 | Locust (M5) | — | — | planned |
| Event rules on the running Elasticsearch (accepted, refused, append-only) | 04 §7, ADR-009 | `uv run shop test events` | — (tests) | — | 52 passed 2026-12-01 (Task 4.1); a check, not a protocol result |
| Event pipeline spike: delay, added page time, faults, outages (observations, not citable as results) | ADR-008, `01` §9 | `bash spike/run.sh 0` and `4`, `spike/run2.sh`, `spike/run3.sh`, `spike/d5.sh` on branch `spike/event-pipeline` | `docs/report/notes/spike-4.2-event-pipeline.md` | `local/spike42/` (runs at daad730, 9f0a376, 15d576d, 59864f0, 15a5020) | done 2026-12-02 (Task 4.2); decision D by the supervisor |
| Module events accepted by the real stream rules; down → delivered once after recovery; 400 final | 04 §7, ADR-008 | `uv run shop test events` | — (tests) | — | 55 passed 2026-12-02 (Task 4.3: +3 in `tools/tests/test_module_events_es.py`); a check, not a protocol result |
| Module cart and purchase events accepted by the real stream rules | 04 §7 | `uv run shop test events` | — (tests) | — | Task 4.4: 3 events added to `module_events()` in `tools/tests/test_module_events_es.py`; a check, not a protocol result |
| Task 4.3 manual test: event delays 0.1–0.7 s, `search`↔`click` link, masks (observations, not protocol results) | 04 §11.4 context | built-in browser + read-only `_search` as `shop_tools` | STATUS (4.3) | — | done 2026-12-02; the protocol's freshness probe is Task 4.6 |
| Event → Kibana delay | 04 §11.4 | probe events (M4) | — | — | planned |
| Events stored, dashboard load | 04 §11.5 | REES46 replay (M7) | — | — | planned |
| M3 regression gate (clean start, snapshot, import, fallback, freshness, NDCG on a fresh index) | 03 §9 items 1–5, 10 | `docs/report/notes/M3.md` | `docs/report/notes/M3.md` | `results/ndcg-dev-both-20261128T213930Z`, `results/probe-products-20261128T213906Z` (isolated stack) | done 2026-11-28 (Task 3.7) |
