# Changelog

Milestone releases promoted from `develop` to `main` (`docs/ai/03_GIT_TESTING_PIPELINE.md` §2, §13). Details in the
milestone notes (`docs/report/notes/`).

## v1.0 — 2026-12-27

First complete version. Same shop, search and dashboards as `m9-extras`.

### What works now
- **Installation from the README alone**, tested on new Linux machines; a GitHub workflow repeats it when the README changes.
- `uv run shop db create` also installs our module: before, a new installation could not import the catalog.
- **Usefulness study** from 14 public posts of shop owners (`docs/pilot/e6-results.md`): of 5 needs, 0 fully met, 4 partly met, 1 not met.
- Final report finished; final checks passed (`docs/report/notes/M11.md`).

### Known limitations
- **Missed targets:** the detection finds 52 % of the hidden products (target 80 %); the dashboards load in 5.75 to 7.95 s (target 5 s).
- Installation not tested on a new Windows or macOS computer. No shop owner has used the system.
- With Elasticsearch down, the very first search after a start can take several seconds (8.4 s seen once).

## m9-extras — 2026-12-27

### What works now
- **Search bar:** popular searches and products while typing, typing mistakes included; Odoo's own suggestions when Elasticsearch is slow or down.
- **Filters with counts** on the results page: in stock only, brand, price, category.
- **"Customers asked for" list:** matching products of the whole catalog, and direct actions (add a synonym, publish, create a product).
- No regression: dev NDCG@10 0.532 and search page p95 299 ms (295 ms at M8, same traffic).

### Known limitations
- After the update, run `docker compose up -d` once: the search user gets the rights on the new index `shop-suggestions`.
- The M8 results were measured before these features (tag `m8-freeze`). The detection now treats a filtered search as part of the search before it.
- The simulated shoppers use neither the suggestions nor the filters; the Kibana dashboards do not show the filters.

## m8-evaluation — 2026-12-26

### What works now
- The evaluation campaign is measured and reported: `docs/evaluation/results.md` (targets against results, deviations, scope review).
- **Met:** search quality (tuned search NDCG@10 0.547, Odoo 0.309, 700 test queries run once), page speed, freshness, event volume, and no
  failed request while Elasticsearch is stopped under load.
- Detection thresholds frozen (*a* = 2, *b* = 3, *r* = 0.5, *c* = 15; ADR-010, tag `m8-freeze`).
- Synonyms survive an Elasticsearch restart; the first searches after a start no longer load a library inside the time limit.
- Measuring tools: `shop eval hide`, `detection`, `detection-spread`, `ndcg --set test|test-typo`, `misses`, `speed`, `figures`, `dashboards`; campaign
  profiles for the simulated shoppers, with a planned Elasticsearch outage.

### Known limitations
- **Missed targets:** the detection finds 52 % of the hidden products (target 80 %), and very few when shoppers click on almost anything; the
  dashboards load in 5.75 to 7.95 s (target 5 s).
- The out-of-stock signal could not be evaluated: too little demand reaches sold-out products.
- Restoring a snapshot does not reset the stock flags in the search index: run `uv run shop index rebuild` after it.
- M10 (semantic search) is dropped; M9 (shop extras) comes next.

## m7-replay — 2026-12-17

### What works now
- `uv run shop data fetch rees46` and `data profile rees46`: October 2019 of the REES46 dataset (42.4M events) is
  fetched with checksums and license, kept as the Kaggle zip and profiled (aggregates only).
- `uv run shop replay --from --to --speed [--max-rate] [--batch]` and `--resume`: REES46 events stream into the
  event stream as if live (`source: rees46`, `traffic: replay`), time-shifted to now and paced by speed, with a
  checkpoint, a clean Ctrl+C, live events/s and lag, resource samples and a disk guard. No row is stored twice.
- The stream holds 10,201,396 replayed events (Oct 1–8, `results/summary/rees46-volume.md`); dashboard
  "7 · Volume" shows them; `uv run shop replay summary` records a run.
- Milestone note: `docs/report/notes/M7.md`; what is left: `docs/report/notes/perspectives.md`.

### Known limitations
- Only October 2019 is fetched; REES46 has no search events (volume and dashboards only).
- Replay time is compressed (8 days in about an hour of `@timestamp`, 2026-12-17); these events leave the
  dashboards' "last 30 days" view around mid-January 2027.
- A long run on this laptop needs other applications closed (the first volume session froze on host memory).
- Reduced regression gate (items 1, 6, 8, 9, 10; others carried over from M6, nothing they cover changed).

## m6-loop — 2026-12-16

### What works now
- An hourly Odoo job (and "Run now") reads the shop's events in Elasticsearch and stores lost-demand signals:
  zero-result searches, unsatisfied searches (no click or add-to-cart on any page of the search) and out-of-stock
  products with demand, with distinct shoppers and a trend; signals resolve when the demand is gone. Thresholds
  and window in Website › Settings.
- Restock proposals for out-of-stock products with a vendor, with a suggested quantity; "Approve" writes a draft
  RFQ per vendor (never confirmed by the module), "Dismiss" asks a reason. Products without a vendor and queries
  that found nothing useful become "Customers asked for" entries (basic version).
- `uv run shop scenario full-loop [--auto]` runs the loop end to end and times each stage: virtual shoppers click a
  product, it sells out, the job proposes it, the buyer approves, confirms and receives, and search finds it in
  stock again (about 18 s with `--auto`; about 6 min with a human buyer, almost all of it the buyer's steps).
- The development server runs crons only on the shop database, never on the module tests' throwaway database.
  Milestone note: `docs/report/notes/M6.md`.

### Known limitations
- Detection thresholds are the defaults of `04` §8.2, not yet derived from the dev data; detection recall (E2) is
  measured in M8.
- A sold-out product sinks below every in-stock match, so search alone produces little demand for it once sold out.
- "Customers asked for" is basic (full FR10 in M9); run thresholds show as raw JSON on the run form.
- Regression gate 2026-12-16 (items 1–7, 9, 10): the full loop passes on a fresh stack (19.06 s), NDCG dev
  reproduced (`es_tuned` 0.5323 vs 0.5320); clean start 309 s (target 300 s), and the first search after the full
  import and index rebuild failed once (HTTP 500 after 172 s, cause not established).
- No REES46 replay yet (M7).

## m5-shoppers — 2026-12-16

### What works now
- Virtual shoppers (Locust 2.47.0, run from WSL) replay real ESCI queries against the shop: search with typos and
  retries, click by the ESCI labels, add to cart, guest checkout with the demo payment provider, through the
  browser's own requests. Every request is tagged `traffic: virtual` with its run ID.
- `uv run shop shoppers run --profile smoke|load` writes Locust's statistics, an HTML report and `run.json` to
  `results/shoppers-<profile>-<time>/`; detection and speed profiles come in M8.
- `uv run shop shoppers watch-db` samples what Odoo's database sessions wait on during a run and dumps the workers'
  stacks when they hang.
- Order e-mails are sent by Odoo's cron every minute (`sale.async_emails`): with 4 workers and 50 shoppers, 6,011
  requests, 0 failures, search page p50 0.32 s, p95 2.0 s (informal; E3 is measured in M8).
- Also in this release: the Kibana overview dashboard and redesign (Task 4.8) and protocol v1.2 (E6 by a
  public-sources study; the interviews are cancelled). Milestone note: `docs/report/notes/M5.md`.

### Known limitations
- The shopper model's rates are assumptions; the speed readings are informal (one laptop, one run each).
- Order e-mails arrive up to about a minute after the order; under load the e-mail cron retries after
  serialization failures (nothing lost).
- `run.json` marks a run dirty while untracked files exist; Locust's statistics can miss the last steps of a
  checkout cut by the end of a run.
- Regression gate 2026-12-16 (items 1–6, 9, 10): all pass; clean start 204 s, snapshot restore 71 s, NDCG dev
  reproduced (`es_tuned` 0.5321 vs 0.5320); after an Elasticsearch restart the shop falls back for about 46 s.
- No lost-demand logic or REES46 replay yet (M6–M7).

## m4-events — 2026-12-04

### What works now
- Every shop `search`, result `click`, `product_view`, `add_to_cart`, `remove_from_cart` and `purchase` (one per order
  line) becomes an event in the Elasticsearch data stream `shop-events`, searchable in about a second (p95 1.14 s, max
  2.06 s over 200 probe searches: `results/summary/freshness-events.md`). The page never calls Elasticsearch and never
  fails because of an event; events wait in an outbox while Elasticsearch is down and arrive after (ADR-008).
- The stream refuses incomplete or unknown events (strict mapping + ingest pipeline, ADR-009). Events are anonymous:
  session hash, masked emails and phone numbers, no IP or user agent. Test traffic is tagged and hidden by default.
- Six Kibana dashboards as code (`kibana/dashboards.ndjson`): live activity, purchase funnel, top searches, zero-result
  searches, demand by category (synthetic categories), search performance; `uv run shop kibana import`.
- `uv run shop probe events` measures event freshness; `uv run shop test events` checks the stream's rules.
- Module 19.0.0.8.0; 798 tools tests, 55 event tests, 131 module tests including Elasticsearch. Milestone note:
  `docs/report/notes/M4.md`.

### Known limitations
- The funnel counts sessions per step without checking their order; bots count as `human`; a forged `sid` makes a
  fake click; `session.id` changes at login and logout.
- The Docker host's clock steps back about every 30 s: the event pipeline tolerates 5 s, other code was not checked.
- At the gate: clean start 375 s (target 300 s), snapshot restore 184 s (target 60 s), shop back on Elasticsearch
  128 s after its restart; not investigated. Module tests had flaky HTTP read timeouts under load (pass on a rerun).
- No lost-demand logic, virtual shoppers or REES46 replay yet (M5–M7). No shop-owner interview yet (Task 1.6).

## m3-search — 2026-11-28

### What works now
- The shop's search runs on Elasticsearch (versioned index as code, alias swap, incremental sync): typo tolerance,
  synonyms, in-stock products first, pages, filters and sort as before. A change is searchable in about a second
  (`results/summary/freshness-products.md`); if Elasticsearch fails, the shop uses Odoo's own search.
- Search synonyms are managed in Odoo (Website > Configuration > Search synonyms), 20 starting rules, ranked in tiers.
- Evaluation harness: NDCG@10 on 300 dev queries with intervals and paired tests (`results/summary/ndcg-dev-both.md`);
  the tuned search is above Odoo's own search and above Elasticsearch out of the box on dev (the test set is unread).
- Module 19.0.0.6.0; 652 tools tests, 85 module tests including Elasticsearch. Demo script:
  `docs/report/notes/M3-checkpoint.md`.

### Known limitations
- The in-stock rule costs NDCG (ESCI labels ignore stock); a sold-out exact match comes after weaker in-stock matches.
- The first search after an Elasticsearch restart can fall back once. Snapshot restore took 78 s at the gate (target
  60 s).
- No events, dashboards or lost-demand logic yet (M4–M6). No shop-owner interview yet (Task 1.6).

## m2-catalog — 2026-11-19

### What works now
- `uv run shop data fetch esci` downloads Amazon ESCI (Apache-2.0) at a pinned commit, every file checked against its
  official SHA-256; `shop data build-slice` builds, from a fixed seed, 300 dev and 700 test queries, their 20,117
  relevance judgments and a 19,869-product catalog, byte-identical on every run.
- Prices, stock, categories (22 + Other) and 20 vendors are **synthetic** (ESCI has none), generated from the same
  seed and labelled synthetic in every report. Hidden products for the lost-demand test (protocol v1.1).
- The evaluation protocol is fixed by git tags before any result: `protocol-v1`, then `protocol-v1.1` (hidden sets).
- `uv run shop import catalog` imports the catalog into Odoo over JSON-2 (442 s for 19,869 products), with stock from
  real inventory adjustments, cost = vendor price, no sales tax, availability shown and out-of-stock orders refused;
  a second run changes nothing. `shop import verify` compares random products with their source rows. Module
  19.0.0.2.0 adds a Brand field. Snapshot `baseline-catalog` holds this shop.
- `uv run shop eval baseline-search` measures Odoo's own shop search: no result for 73 of 300 dev queries (24 %).
- Tests: 410 tools tests, 15 module tests including Elasticsearch.

### Known limitations
- Shop search still uses Odoo's own search (Elasticsearch from M3); no events, dashboards or lost-demand logic yet.
- Synthetic categories come from keywords: right for about 13 of 18 products in a manual review. No product images
  (ESCI has none).
- The search listing shows no "Out of stock" badge (Odoo's sold-out ribbon is not configured; product pages show it).
- Data and snapshots are local only (git-ignored); a new machine rebuilds them with `shop data fetch`, `build-slice`
  and `import catalog`.
- A clean start took 387 s at the M2 regression check (over the 5-minute target) while other projects' containers
  shared the Docker engine; on a fresh stack the cluster health is yellow (a Kibana 9.5 index asks for a replica).
- Shop-owner interview #1 (Task 1.6) not done yet; academic approval of protocol v1.1 not asked yet.

## m1-stack — 2026-11-14

### What works now
- The whole stack starts with one command (`uv run shop up`): Odoo 19 Community, PostgreSQL 16, Elasticsearch and
  Kibana 9.5.5 on the free Basic license, security on, ports on localhost only. Clean start healthy in 93 s.
- `uv run shop db create` builds the shop database (website, guest checkout, Demo payment provider, integration user
  with a JSON-2 API key); `shop snapshot save / restore` brings a state back in under a minute.
- Module `website_sale_lost_demand` 19.0.0.1.0 installs from Apps; Settings › Website shows the Elasticsearch status
  (reachable, version, license, health, circuit) and keeps working when Elasticsearch is down.
- `uv run shop doctor` checks the machine, the stack, Elasticsearch, Kibana and Odoo.
- Tests: 266 tools tests (`shop test tools`), 13 module tests including Elasticsearch (`shop test module --es`).
- CI on every pull request: lint, tools tests on Ubuntu and Windows, compose validation, and the module installed and
  tested on a fresh database against the real stack; all required on `develop` and `main`.
- Odoo can be debugged in Docker from PyCharm (`docs/setup/PYCHARM.md`, run configurations in `.run/`).

### Known limitations
- Shop search does not use Elasticsearch yet (M3); no events, dashboards or lost-demand logic yet (M4–M6); the catalog
  is empty until the ESCI import (M2).
- Python changes need an Odoo restart: the repository is on the Windows drive, so the container gets no file-change
  events (ADR-014).
- Docker debugging needs PyCharm Professional (trial until 2026-11-14 or 15; free JetBrains student license chosen,
  application by the supervisor).
- The doctor does not honour `COMPOSE_PROJECT_NAME`: with a second Compose project its port checks fail.
- Shop-owner interview #1 (Task 1.6) not done yet.
