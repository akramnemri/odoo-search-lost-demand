# Figures: diagrams and screenshots

Diagrams are kept as Mermaid sources (they render on GitHub and export to SVG/PNG with any Mermaid tool), so a
figure changes with the code it shows. Screenshots are listed with what they must show; capture them on the
labelled synthetic catalog and never with personal data. Earlier lists: [M1](../notes/M1.md),
[M2](../notes/M2.md) ("Screenshots to capture").

State 2026-12-18 (report draft v3, `docs/report/latex/`): the report uses film stills for S3.7, S3.8, S4.4,
S4.7, S4.11, S4.15, S6.5, S6.7 and S7.3 (`../film/report-stills/`, kept out of git), and new captures of a product
page, the Locust report of the 2026-12-17 load run, and the Algolia and Doofinder home pages. The diagrams of the
report are drawn in TikZ: use case (two parts), class, search sequence, and the lost-demand loop (activity). The
other S items stay "to capture".

## D1 — Incremental product sync (Task 3.2, FR1)

```mermaid
sequenceDiagram
    autonumber
    actor M as Manager / shopper
    participant O as Odoo (request)
    participant DB as PostgreSQL
    participant C as Cron worker
    participant ES as Elasticsearch (alias shop-products)
    M->>O: change price / stock / publish (or a sale reserves stock)
    O->>O: hook after super(): _enqueue(template id)
    O->>DB: pre-commit: INSERT outbox row + ir.cron.trigger
    O->>DB: COMMIT (change and row together)
    DB-->>C: NOTIFY cron_trigger (after commit)
    C->>DB: lock rows (FOR UPDATE SKIP LOCKED), merge per product
    C->>DB: read products as they are now (free_qty, published, ...)
    C->>ES: _bulk?require_alias=true (index / delete)
    ES-->>C: per-item result
    C->>DB: delete sent rows; refused rows: retry later (backoff)
    Note over ES: searchable after the 1 s refresh
```

## D2 — Rebuild and sync never overlap (Task 3.2)

```mermaid
sequenceDiagram
    participant R as Rebuild (button or CLI)
    participant L as PostgreSQL advisory lock
    participant S as Sync job
    participant ES as Elasticsearch
    R->>L: take lock (own cursor; waits for a running sync batch)
    R->>R: open a NEW reading cursor (snapshot after the lock)
    S->>L: try lock: busy -> skip, rows wait
    R->>ES: load shop-products-v(N+1), count check, swap alias
    R->>L: release; make waiting rows due; trigger the sync
    S->>ES: send rows enqueued during the rebuild into the new index
```

## D3 — Outage (Task 3.2, reliability §13)

```mermaid
flowchart LR
    A[Product change] --> B[(Outbox row)]
    B --> C{Elasticsearch answers?}
    C -- no: down / timeout --> D[Rows untouched, job ends normally] --> E[Next minute: try again]
    E --> C
    C -- yes --> F{Item accepted?}
    F -- yes --> G[Row deleted]
    F -- no --> H[attempts+1, retry in 30 s, 60 s, ... max 1 h; shown in Settings and doctor]
```

## D4 — Shop search with fallback (Task 3.3, FR2–FR3, reliability §13)

```mermaid
sequenceDiagram
    autonumber
    actor S as Shopper
    participant C as /shop controller (our override)
    participant ES as Elasticsearch (alias shop-products)
    participant O as Odoo ORM (native search)
    S->>C: GET /shop?search=royal blue bedspreads
    alt search text and circuit closed
        C->>ES: _search (engine es_tuned_stock, published + website + category filters, 1,000 IDs)
        ES-->>C: ranked template IDs (within 500 ms)
        C->>O: search(Odoo's shop domain AND id in IDs)
        O-->>C: allowed products
        C->>C: keep Elasticsearch's order (or the chosen sort)
    else error, timeout or circuit open
        C->>O: super(): every word ilike name / reference / descriptions
        O-->>C: native results
    end
    C-->>S: product grid, pages, categories, filters (Odoo's templates)
```

## Screenshots to capture — M3

| # | Screen | What it must show | State |
|---|---|---|---|
| S3.1 | Odoo › Settings › Website › Lost-demand search | "Product index: In sync", index `shop-products-v5`, 19,869 / 19,869; "Product changes: Up to date" | to capture |
| S3.2 | Same block, Elasticsearch stopped, after a price change | "Unreachable", "1 product changes waiting" | to capture |
| S3.3 | Odoo › Settings › Technical › Scheduled Actions | "Lost-demand search: sync product changes to Elasticsearch", every 1 minute | to capture |
| S3.4 | Terminal | `uv run shop probe products` output with p50/p95/max | to capture |
| S3.5 | Kibana › Discover (or Dev Tools, read-only) | one product document before and after a stock change (`free_qty`, `in_stock`) | to capture |
| S3.6 | Terminal | `uv run shop index rebuild`: "moved from shop-products-v4", count OK | to capture |
| S3.7 | Shop › `/shop?search=royal blue bedspreads` | results found by Elasticsearch (Odoo's own search finds none for the plural, baseline screenshot 3) | captured (film still, in the report) |
| S3.8 | Shop › `/shop?search=theottle cable` | throttle cables despite the typo, with the category list | captured (film still, in the report) |
| S3.9 | Shop, Elasticsearch stopped | same search still answers (Odoo's results), no error page | to capture |
| S3.10 | Terminal | `uv run shop eval ndcg --engine all --mode both`: progress, per-engine NDCG@10 with intervals, Holm p-values | to capture |
| S3.11 | `results/summary/ndcg-dev-both.md` (rendered) | the generated dev table with the consistency section | to capture |
| S3.12 | `results/summary/tuning-dev.md` (rendered) | the tuning table: one row per experiment, decision column | to capture |
| S3.13 | Odoo › Website › Configuration › Search synonyms | the list of the 20 starting rules, and a rule's form with "Sent to search" | to capture |
| S3.14 | Shop, a rule "laptop, pc" | `/shop?search=pc`: more results, PC products still first (typed words rank first) | to capture |

## D5 — From an event to the event stream (Task 4.1, FR6)

```mermaid
flowchart LR
    S[Sender: Odoo, probes, replay<br/>read and add only] -->|create, _id = event.id| P[Pipeline shop-events-ingest<br/>stamps event.ingested<br/>required fields, known values, id]
    P -->|missing or unknown value: 400| X[Refused]
    P --> M[Strict mapping, 04 section 7]
    M -->|unknown field or wrong type: 400| X
    M -->|same id again: 409| X
    M --> D[Data stream shop-events<br/>new backing index at 10 GB or 90 days, nothing deleted]
    D --> K[Kibana data view Shop events]
```

## D6 — Event pipeline chosen in Task 4.2 (ADR-008)

```mermaid
sequenceDiagram
    participant R as Shopper request
    participant DB as PostgreSQL (outbox)
    participant T as Background thread (one per process)
    participant J as Flush job (ir.cron)
    participant ES as Elasticsearch shop-events
    R->>DB: pre-commit: insert event row (savepoint, never raises)
    R->>DB: commit (page, order and event together)
    R-->>T: post-commit: wake (at most once per second)
    R->>R: response sent
    T->>DB: short cursor: ir.cron._trigger() unless a trigger waits
    J->>DB: read rows (SKIP LOCKED)
    J->>ES: bulk create, _id = event.id
    ES-->>J: 201 / 409 / 400 final, 429 / 5xx retry
    J->>DB: delete settled rows (every minute if no wake-up)
```

## Screenshots to capture — M7

| # | Screen | What it must show | State |
|---|---|---|---|
| S7.1 | Terminal: `uv run shop replay --from 2019-10-20T10:00 --to 2019-10-20T11:00 --speed 60`, stopped with Ctrl+C, then `--resume` (Task 7.3) | the live lines (events/s, lag, replay time, row), "Stopped … Resume with …", the resume reading up to the checkpoint's row and "Finished" | to capture |
| S7.2 | Kibana › Discover, data view "Shop events", `source: rees46`, last 15 minutes (Task 7.3) | the histogram of the replayed hour compressed into about a minute, with the gap of the pause; one event's fields (`traffic: replay`, `labels.run_id`) | to capture |
| S7.3 | Kibana › "7 · Volume" over the last 30 days, after the Task 7.4 run (Task 7.4) | the stored total (≥ 10 million), replayed events by type over time, the top 10 categories; the tab bar with "Volume" | captured (film still, in the report) |
| S7.4 | Terminal: the Task 7.4 volume run's last lines and `uv run shop replay summary` (Task 7.4) | "Finished: … stored", the summary line with the `rees46` total | to capture |

## Screenshots to capture — M6

| # | Screen | What it must show | State |
|---|---|---|---|
| S6.1 | Odoo › Website › Settings, block "Lost-demand detection" (Task 6.1b) | the eight thresholds with their defaults (7 days, 2 shoppers, 3, 5, 0.60, 120 s, 10, 0.20) and the help text | to capture |
| S6.2 | Terminal: `odoo shell`, `env["lost_demand.detector"]._detect()` after the 6.1b manual test (Task 6.1b) | the window and a zero-result signal for the query searched by hand (value, sessions, trend) | to capture |
| S6.3 | Odoo › Purchase › Lost demand › Signals, as a buyer (Task 6.2) | active signals grouped by kind: query or product, value, distinct shoppers, trend badge, "In the latest run" | to capture |
| S6.4 | Odoo › Purchase › Lost demand › Runs, as a shop manager, after "Run now" (Task 6.2) | the "Run now" button, a scheduled and a manual run, the window end, counts and duration; one run form with its thresholds and what was read | to capture |
| S6.5 | Odoo › Purchase › Lost demand › Restock proposals, grouped by vendor (Task 6.3) | proposals to decide with add-to-cart attempts, suggested quantity and quantity; two selected with "Approve" and "Dismiss" | captured (film still, in the report) |
| S6.6 | Odoo › Purchase › RFQ made by "Approve" (Task 6.3) | a draft RFQ, Origin "Lost demand", the product, quantity and vendor price; status RFQ (not confirmed) | to capture |
| S6.7 | Odoo › Purchase › Lost demand › Customers asked for, as a buyer (Task 6.3b) | entries grouped by status: queries and vendor-less products, count, shoppers, trend; "Mark handled" and "Ignore" | captured (film still, in the report) |
| S6.8 | Odoo › "Mark handled" wizard on an asked-for entry (Task 6.3b) | the action taken list ("Synonym added", …), the note required for "Other" | to capture |
| S6.9 | Terminal: `uv run shop scenario full-loop` (human mode) waiting at "YOUR TURN" (Task 6.4a) | the chosen product, the shoppers and events stages, "sold out … not in the first 3 pages any more", the job's run and proposal, the instruction to approve | taken 2026-12-16 (manual test of Task 6.4a, run scenario-full-loop-20261216T193803Z) |
| S6.10 | Odoo › Purchase › Lost demand › Restock proposals, the scenario's proposal selected, then the draft RFQ it made (Task 6.4a) | product, vendor, suggested quantity; after Approve the RFQ (Origin "Lost demand", status RFQ) | taken 2026-12-16 (manual test of Task 6.4a, run scenario-full-loop-20261216T193803Z) |
| S6.11 | Odoo › the RFQ confirmed (Purchase Order) and its receipt validated (Done) (Task 6.4a) | order status, the Receipt smart button, the receipt with the received quantity | taken 2026-12-16 (manual test of Task 6.4a, run scenario-full-loop-20261216T193803Z) |
| S6.12 | Terminal: the scenario's final timings, and the shop search page showing the product in stock again (Task 6.4a) | the nine stages with times, "Loop closed in …"; the product on the first result page, its page with "Add to cart" | taken 2026-12-16 (manual test of Task 6.4a, run scenario-full-loop-20261216T193803Z) |

## Screenshots to capture — M5

| # | Screen | What it must show | State |
|---|---|---|---|
| S5.1 | Locust web UI (http://localhost:8089), Statistics tab, during the Task 5.1 manual test | 2 users; the grouped rows `/shop?search=[q]` and `/shop/[product]?sid=[sid]&pos=[pos]`, 0 failures | to capture |
| S5.2 | Kibana › "1 · Live activity" during the same run | searches and clicks under traffic `virtual` | to capture |
| S5.4 | Terminal: `uv run shop shoppers run --profile load` (Task 5.3) | the summary table: 50 shoppers, 0 errors, search page p50 and p95 | to capture |
| S5.3 | Odoo › Sales › Orders after the Task 5.2 manual test, and Kibana › "2 · Purchase funnel" | confirmed orders of "Virtual shopper N" (synthetic); `add_to_cart` and `purchase` under traffic `virtual` | to capture |

## Screenshots to capture — M4

| # | Screen | What it must show | State |
|---|---|---|---|
| S4.1 | Kibana › Discover, data view "Shop events" | the sample event: `event.type: search`, `traffic: probe`, `@timestamp` and `event.ingested` | to capture (4.1 manual test) |
| S4.2 | Terminal | `uv run shop test events`: 52 tests passed | to capture |
| S4.3 | Shop search results, browser developer tools or the link's address | a result link ending in `?sid=<uuid>&pos=2` (Task 4.3) | to capture (4.3 manual test) |
| S4.4 | Kibana › Discover, data view "Shop events" | a `search` and its `click` with the same `search.id`, `traffic: human`, the hashed `session.id` | to capture (4.3 manual test) |
| S4.5 | Kibana › Discover, data view "Shop events", filter `event.type: add_to_cart or remove_from_cart or purchase` | a guest's `add_to_cart`, `remove_from_cart` and the `purchase` events of the order (same `session.id`, `order.id` = the order reference, `order.line_amount`) | to capture (4.4 manual test) |
| S4.6 | Odoo › Sales › the order of the 4.4 manual test | the order reference that `order.id` repeats (no customer data in the event) | to capture (4.4 manual test) |
| S4.7–S4.12 | Kibana › Dashboards › "1 · Live activity" … "6 · Search performance" | each dashboard with the default filter pill, 5 s refresh, panels filled by the manual-test traffic; since Task 4.8 also the tab bar, the ⓘ descriptions and the shared colours | to capture after the 4.8 manual test (restyled in 4.8; the milestone note lists them) |
| S4.13 | Kibana › Dashboards › "0 · Overview" (Task 4.8) | the whole page: tab bar, the four neutral tiles, the open sections (bullet gauges, the ordered funnel, the tables); one ⓘ open; collapse one section to show it folds; ideally once in the light and once in the dark theme | to capture (4.8 manual test) |
| S4.14 | Kibana › "2 · Purchase funnel" (Task 4.8) | the ordered funnel (Vega) next to the unordered one (Lens) on the same traffic, ideally with a session that clicked without searching, so the two differ | to capture (4.8 manual test) |
| S4.15 | Kibana › "4 · Zero-result searches" (Task 4.8) | the tiles and the bullet gauge against the 10 % display target, the share over time with its target line | to capture (4.8 manual test) |
| S4.16 | Kibana › Canvas › "Shop live — wall screen", full-screen mode (Task 4.8) | the 1920 × 1080 dark screen: five tiles, searches per 30 minutes, events by type, latest searches, top zero-result queries | to capture (4.8 manual test) |
| S4.17 | Design mockups (Task 4.8 redesign, 2026-12-12): Claude artifact "Shop dashboards redesign mockups" (owner-only link in the session; export the canvas as an image) | before → after: the overview in light and dark and the zero-result detail page, drawn from the demo-run numbers of 2026-12-12, next to a screenshot of the first version (title band, semicircle gauges) | to capture (mockups exist; old look only in git history: commit 3c5d4f6) |
| S9.1 | Shop › search bar, after typing "sams" (Task 9.1) | two popular searches with the magnifier, then products with price and category | captured 2026-12-27, `images/stills/S9.1-search-bar-sams.png` |
| S9.2 | Shop › search "headphones", brand menu open (Task 9.2) | the bar of filters with the number of products of each brand | captured 2026-12-27, `images/stills/S9.2-filters-headphones-brand.png` |
| S9.3 | Odoo › Purchase › Lost demand › Customers asked for, one entry open (Task 9.3) | the matching products and the buttons Add synonym, Create product, Publish | captured 2026-12-27, `images/stills/S9.3-customers-asked-for-entry.png` |
| S11.1 | Odoo › Purchase › Lost demand › Signals, group "Out-of-stock demand" open (Task 11.2, need N5) | 8 sold-out products with their demand and number of shoppers | captured 2026-12-27, `images/stills/S11.1-signals.png` |
| S11.2 | Odoo › Purchase › Lost demand › Restock proposals (Task 11.2, need N6) | 6 proposals to decide, with vendor and quantity | captured 2026-12-27, `images/stills/S11.2-proposals.png` |
| S11.3 | Odoo › Purchase › Lost demand › Customers asked for (Task 11.2, need N8) | failed searches with counts and trend | captured 2026-12-27, `images/stills/S11.3-asked-for.png` |
