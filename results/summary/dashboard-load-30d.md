# Dashboard load time over 30 days (informal, 04 §11.5)

Measured 2026-12-18 by the agent, informal (the campaign measure is Task 8.x). Stack: one 16 GB Windows laptop,
Kibana `mem_limit` 2 GB, Elasticsearch 3 GB; about 10.2M `rees46` events plus shop events in the stream.

**Method.** Built-in browser (Chromium), user signed in. Each load is a full page load
(`/app/dashboards?r=<new value>#/view/<id>?_g=(time:(from:now-30d,to:now))`), so it includes Kibana's own start-up.
Time = from navigation start until every element with Kibana's `data-render-complete` marker reads `true`
(polled every 50 ms). 5 loads per dashboard, one after another, nothing else running. A first try with iframes
stalled Kibana (CPU 98 %, loads never completed) and was discarded.

| Dashboard | Loads (s) | Median (s) | < 5 s |
|---|---|---|---|
| 0 · Overview | 5.98, 4.92, 5.02, 4.72, 4.81 | 4.92 | yes |
| 1 · Live activity | 2.69, 3.31, 2.51, 3.20, 2.33 | 2.69 | yes |
| 2 · Purchase funnel | 3.27, 2.50, 2.60, 2.64, 2.69 | 2.64 | yes |
| 3 · Top searches | 2.33, 2.44, 2.23, 2.32, 2.50 | 2.33 | yes |
| 4 · Zero-result searches | 2.67, 2.65, 2.30, 2.59, 2.61 | 2.61 | yes |
| 5 · Demand by category | 6.31, 5.95, 5.81, 4.49, 5.61 | 5.81 | **no** |
| 6 · Search performance | 7.13, 7.25, 7.74, 6.10, 7.39 | 7.25 | **no** |
| 7 · Volume | 6.71, 6.37, 7.45, 5.96, 6.84 | 6.71 | **no** |

The two dashboards the protocol names (5 Demand by category, 7 Volume) miss the 5 s target on this laptop when
Kibana's start-up is counted. Not measured here: the time inside an already open Kibana (switching dashboards or
refreshing), which leaves out the start-up.

## Speed under load (informal, same day)

`uv run shop shoppers run --profile load` (50 shoppers, spawn 5/s, 600 s; run `shoppers-load-20261217T223513Z`,
`report.html` in the run folder): 4,016 requests, 0 % errors. Search page `/shop?search=` p50 4.1 s, p95 9.1 s
(1,223 requests); product page p50 2.3 s, p95 5.2 s; all requests p50 2.8 s, p95 8.6 s. Whole Odoo page time
(Odoo workers, Elasticsearch, event outbox) on one laptop, not Elasticsearch alone. E3 is measured in M8.
