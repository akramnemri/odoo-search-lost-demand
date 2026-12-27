# Evaluation results

Milestone 8, measured 2026-12-24 to 2026-12-26 on the configuration frozen by the tag `m8-freeze`. Method:
[`protocol.md`](protocol.md) (v1.4). Every number below is copied from the linked table, which a committed script wrote
from a recorded run. Prices, stock levels, categories, vendors and shoppers are **synthetic**.

## 1. Targets and results

| # | What | Target | Result | Met |
|---|---|---|---|---|
| E1 | Search quality, 700 test queries, NDCG@10 | tuned search highest of the three | **0.547** tuned, 0.497 plain Elasticsearch, 0.309 Odoo | **yes** |
| E2 | Hidden products found (recall) | ≥ 80 % | **52 %** after 45 min; 38 % on average after 20 min (26–48 %) | **no** |
| E3 | Search page, 95 % of requests | < 1 s | **0.32 s** (0.30 s before the clock correction, §4) | **yes** |
| E3 | Elasticsearch query, p95 | < 100 ms | **40 ms** (38–43 ms, before the clock correction of about 5 %) | **yes** |
| E4 | Event searchable, and visible in Kibana, p95 | < 10 s | **1.25 s**, and 6.25 s with the dashboard's refresh | **yes** |
| E4 | Product change searchable, p95 | < 60 s | **1.24 s** | **yes** |
| E5 | Events stored | ≥ 10 million | **10.2 million** | **yes** |
| E5 | Dashboards load, median | < 5 s | **5.75 s to 7.95 s**, all eight above the target | **no** |
| E6 | Usefulness | study in the report | 14 public posts, 5 needs: 0 met, 4 partly met, 1 not met ([study](../pilot/e6-results.md)) | done, no pass mark |
| E7 | Elasticsearch stopped for 2 minutes | no failed request | **0 of 1,656** requests failed during the outage | **yes** |

Two targets are missed: the recall of the detection and the loading time of the dashboards.

## 2. Search quality (E1)

![NDCG@10 per engine](../../results/summary/figures/ndcg-test.svg)

Tables: [test queries](../../results/summary/ndcg-test-http.md), [with typing mistakes](../../results/summary/ndcg-test-typo-http.md),
[why queries fail](../../results/summary/ndcg-test-misses.md). Each set was run once.

| Comparison | Mean difference [95 % CI] | p (Holm) |
|---|---|---|
| tuned − Odoo | +0.2373 [+0.2154, +0.2597] | 0.0003 |
| tuned − plain Elasticsearch | +0.0495 [+0.0340, +0.0654] | 0.0003 |
| plain Elasticsearch − Odoo | +0.1878 [+0.1662, +0.2092] | 0.0003 |

- Most of the gain comes from Elasticsearch itself; the tuning adds a smaller, significant part. It is not a gain
  everywhere: against plain Elasticsearch, 388 queries are better, 253 worse and 59 equal.
- **Typing mistakes:** the tuned search loses 0.038, plain Elasticsearch 0.115 and Odoo 0.265. Odoo shows nothing for 177 of
  the 700 queries as written, and for 609 with a typing mistake; the tuned search for 0 and 1.
- **In-stock products first**, the order shoppers really see, costs quality: 0.482 instead of 0.547. The judgments know
  nothing of stock, so this measures the price of the choice, not a fault.
- **Where it fails:** for 39 of the 700 queries the first page of the tuned search has no exact match. In 17 of them the query
  shares no word with any right product (among them Spanish queries and strong misspellings).
- On the 46 queries with a single right product, plain Elasticsearch scores 0.470 and the tuned search 0.434
  (descriptive, not tested).

Odoo's order is not meant to be by relevance, so its row is a baseline, not a competitor.

## 3. Lost-demand detection (E2)

![Recall over time](../../results/summary/figures/detection-recall.svg)

Tables: [campaigns side by side](../../results/summary/detection-spread.md), [D3, the reported campaign](../../results/summary/detection-hidden-test-traffic-1.md),
[D2, the control](../../results/summary/detection-none-traffic-1.md), [D1, the choice of the thresholds](../../results/summary/detection-hidden-dev-traffic-1.md).

| Campaign | Minutes | Recall | Precision |
|---|---:|---:|---:|
| D3 | 45 | 0.522 (236 of 452) | 0.744 (67 of 90) |
| D3–D5 at the same length: mean (range) | 20 | 0.379 (0.257–0.481) | 0.698 (0.618–0.750) |
| D6, shoppers who click on almost anything | 20 | 0.067 (16 of 240) | 0.733 (11 of 15) |

**The target of 80 % is missed in every campaign.** What failed, and why:

- **Too few unsatisfied searches.** In D3, 132 of the 216 missed products that count are below the threshold of 3 unsatisfied
  searches, 55 had every search answered or too recent, and 29 were answered too often. A product counts as searched from
  3 searches, but a query with results needs 3 *unsatisfied* ones: a rare query can count and never be reported.
- **The signal is the missing click.** Elasticsearch almost always shows something, so a missing product rarely gives an empty
  page. When shoppers click on anything (D6), the signal nearly disappears. This is the main weakness of the method.
- **It varies.** Only 22 to 25 hidden queries count in the 20-minute windows of D3–D5, so one query moves the result by points.

**What works:** about 7 reports in 10 point to a hidden or out-of-stock product. With nothing hidden, the control still
reports 55 queries, 30 of them for neither; D3 has 46.7 more reports per hour than the control. A report can therefore mean
"weak results" as well as "missing product": the buyer's check before ordering is needed.

**The out-of-stock signal could not be evaluated.** Shoppers see in-stock products first, so at most 3 products of the
out-of-stock set had any demand in a campaign, and none reached the threshold.

The thresholds were not changed after these results. The detection is a help for the buyer, not a complete list.

## 4. Speed (E3) and outage (E7)

Table: [speed and outage](../../results/summary/speed.md). Three runs of 50 simulated shoppers, on one laptop that also runs the shoppers.

- Search page p95: 295, 325 and 292 ms. **Clock correction:** the clock of the Linux virtual machine ran 4.5 to 4.8 % slow, so
  the real times are longer: 318 ms on average (305–340). The target is met either way.
- One request of 21,647 failed: a payment for a product whose last item had just been sold, correctly refused by Odoo.
- **Outage:** Odoo's own search answered all 797 searches while Elasticsearch was down. Search page p95 rose from 328 to 474 ms. The
  last fallback came 7.5 s after Elasticsearch answered again. No search event was lost: 2,761 for 2,761 pages.

## 5. Freshness (E4) and volume (E5)

Tables: [events](../../results/summary/freshness-events.md), [products](../../results/summary/freshness-products.md),
[volume](../../results/summary/rees46-volume.md), [dashboards](../../results/summary/dashboard-load.md).

- 200 of 200 events and 30 of 30 product changes were found; the slowest took 1.28 s and 1.24 s.
- 10,199,948 replayed events, 1,904 events per second on average (the rate asked for, not the maximum), about 326 bytes each.
- **Dashboards miss the 5 s target.** Without any data they still need 5.09 to 6.94 s: the time is Kibana's own page start on this
  laptop, so cheaper panels would not have changed the result.

## 6. Deviations from the protocol

1. **Volume run on a changed working copy** (protocol D18): the replay of 2026-12-17 was not repeated.
2. **D2 and D3 without an index rebuild.** Restoring the database does not reset the stock flags in the search index: 26 products
   were wrong when this was noticed, before the test set was opened. D2 and D3 may have started with some wrong flags; the
   effect was not measured. The index was rebuilt before the test set, D4–D6, speed, freshness and the outage.
3. **Two measurements discarded and repeated**, because the laptop was on battery, not because of their results: speed run
   `shoppers-speed-20261226T203354Z` (search page p95 420 ms) and the freshness probes `probe-events-20261226T210606Z` (p95 1.23 s) and
   `probe-products-20261226T210958Z` (p95 1.22 s). All met their targets.
4. **Short power cuts kept.** The charger was loose on 2026-12-26: cuts of seconds happened during D2, D4–D6 and the test-set runs, which do
   not measure time, and one of 5 s at the start of the measured time of the first speed run (7 search pages).
5. **A slow clock.** The virtual machine's clock ran 3 to 6 % slow in the campaigns. Campaign lengths are therefore a little longer
   than stated; the scoring uses the corrected wall clock. In the outage run, "minutes 5 and 7" are 4.7 and 6.5 on that clock.
6. **Scripts written after the test results:** the failure analysis, the campaign comparison, the figures and the speed table. The protocol asks
   for every analysis script before. They are descriptive and choose nothing.
7. **Two details fixed before the test set was opened**, left open by the protocol: the English stop words and the plural rule of the
   vocabulary breakdown (`tools/shoptools/eval/breakdowns.py`).

## 7. Threats to validity

The list is in [protocol §10](protocol.md). The ones that matter most for reading these results:

- The detection depends on simulated shoppers. D6 shows how much: another click model takes the recall from 0.48 to 0.07.
- ESCI's judgments come from Amazon's catalog and judges, and every product of our catalog is judged for some query: a real shop has more
  unrelated products. Results without a judgment count as wrong; 67.5 % of the tuned search's top 10 is judged, 76.6 % of Odoo's.
- One laptop, one shop size: the times would differ elsewhere.
- Not shown: that a shop owner finds the reports useful. E6 covers public sources only: 10 of its 14 posts ask what to reorder from sales, which
  the module does not do; none asks for the searches without results.

## 8. Scope review

Decision of the supervisor, 2026-12-26: **M9 is kept, M10 is dropped**.

| Milestone | State | Decision |
|---|---|---|
| M9, shop extras | the three features are written on branches; their Odoo tests have not been run, and the regression check on the dev queries and the speed remains | **keep** |
| M10, semantic search | not started; needs a model, a new service and a new index | **dropped**, described as future work |

Reason for dropping M10: it helps when the query and the product share no word. That is 19 of the 700 test queries (2.7 %), so even a
perfect answer to all of them would raise the average by less than 0.03, for the most expensive remaining task on a 16 GB laptop.
