# E6 — usefulness study: results

Study made on 2026-12-27 with the method of [`e6-method.md`](e6-method.md), committed (7c5eadb) before the first search.
Data: [`e6-search-log.csv`](e6-search-log.csv) (all 160 results, each with its decision and reason) and [`e6-needs.csv`](e6-needs.csv)
(the coded posts). The posts were chosen and coded by the AI assistant of the project; **the developer has not checked the coding yet**.

## 1. Summary

- **14 posts** match the rule: 12 from the Shopify Community, 2 from the Odoo forum. The limit was 25 per source.
- **10 of the 14 ask what to reorder, and how much.** Most want to know it *before* a product runs out, from its sales and its stock.
- **Nobody asks for the central function of the project**, the list of searches without results. Only one post asks to record products the
  shop does not sell, and two ask about the demand for sold-out products.
- **No need is fully met by the module: four are partly met, one is not met.**
- The four commercial tools all report searches without results. In their documentation we found none that turns them
  into purchase proposals. This link is what the module adds, but these posts do not show that shop owners ask for it.

## 2. Needs found in the posts

A post can have several codes, so the counts add up to more than 14.

| Code | Need | Posts | Module |
|---|---|---:|---|
| N6 | know which products to reorder, and how much | 10 (P03–P10, P12, P13) | partly met |
| N5 | see the demand for sold-out products | 2 (P09, P14) | partly met |
| N9 | see a trend over time or by period | 2 (P08, P13) | partly met |
| N0 | see the words typed on Google before reaching the shop | 2 (P01, P02) | not met |
| N8 | record requests for products the shop does not sell | 1 (P11) | partly met |
| N1–N4, N7 | searches in the shop, searches without results or without clicks, typing mistakes, purchase orders | 0 | not walked through |

Four of the 14 are borderline (column `borderline`): P01 and P02 are about Google, P03 about refilling shelves, P05 about a transfer between
locations. Without them, N6 has 8 posts of 10 and N0 none.

Why 146 results were left out: other question (49), outside the dates (42), duplicate (25), page not readable (10), tutorial, advertising,
research or hidden text (8), slow-selling products (3), restocking but no sign of an online shop (3), quality of the search results (3), already
sees the report of searches without results (2), no shop yet (1).

## 3. Comparison with commercial tools

From public documentation, read on 2026-12-27. "Not found" means not found in the pages read, not that the function does not exist.

| | Algolia | Doofinder | Shopify | Searchanise | This module |
|---|---|---|---|---|---|
| Searches without results | yes [A1] | yes [D1] | yes [S1] | yes [E1] | yes |
| Searches without clicks | yes [A1] | rate only [D2] | yes [S1] | not found | yes, with no cart either |
| Compare two periods | yes [A2] | yes [D1] | yes [S1] | choice of one period [E1] | with the previous window only |
| Fix from the report | synonyms, rules [A1] | synonyms, custom results [D1] | not found | redirects, synonyms [E1, E2] | synonym, create or publish a product |
| Export | CSV, XLSX [A2] | not found | not found | CSV, monthly e-mail [E1] | Odoo's list export |
| Stock reports | not found | not found | yes, among them the stock remaining per product [S2] | not found | Odoo's own |
| Searches linked to purchase proposals | not found | not found | not found | not found | **yes**, draft orders the buyer approves |

Shopify's Stocky app suggested purchase quantities, but from sales, and it was retired on 2026-08-31 [S3].

Pages: [A1](https://www.algolia.com/doc/guides/search-analytics/concepts/metrics), [A2](https://www.algolia.com/doc/guides/search-analytics/overview),
[D1](https://support.doofinder.com/search/stats-analytics/overview-stats),
[D2](https://support.doofinder.com/search/stats-analytics/configure-and-improve-search-performance-with-stats-insights),
[S1](https://help.shopify.com/en/manual/reports-and-analytics/shopify-reports/report-types/default-reports/behaviour-reports),
[S2](https://help.shopify.com/en/manual/reports-and-analytics/shopify-reports/report-types/default-reports/inventory-reports),
[S3](https://help.shopify.com/en/manual/products/inventory/stocky/inventory-management/purchase-orders),
[E1](https://docs.searchanise.io/analytics/), [E2](https://docs.searchanise.io/analytics-on-shopify/).

## 4. Walkthrough on the demo

Module 19.0.0.15.0, database of the evaluation stack, virtual shoppers, synthetic stock and vendors. Screenshots S11.1 to S11.3
(`docs/report/kit/figures.md`).

| Need | What the buyer does and sees | What is missing | Verdict |
|---|---|---|---|
| **N6** what to reorder | Purchase › Lost demand › Restock proposals: 6 products to decide, each with a vendor and a quantity (S11.2). Approving one makes a draft order. | Only products **already sold out** that shoppers still look for. No sales history, delivery time, low-stock warning or transfer between locations. Odoo's own reordering rules cover minimum stock. | partly met |
| **N5** demand for sold-out products | Signals › Out-of-stock demand: 8 products, sorted by demand, with the number of shoppers (S11.1). | The people who asked for a back-in-stock notice (P14) are not shown. A product sold out for long is seen less, and M8 could not evaluate this signal. | partly met |
| **N8** products not sold | Customers asked for: 369 searches that failed, with the number of shoppers and an action (S11.3). | The customer cannot leave a request or be told when the product arrives, which P11 asks for. Recall in M8: 52 % for a target of 80 %. | partly met |
| **N9** trend | Each signal shows its value, the previous window and up, flat or down. | Demand only, not sales by period next to the stock (P08) or a minimum computed from sales (P13). On the demo everything reads "up", because there is no earlier traffic. | partly met |
| **N0** words typed on Google | Nothing. | Google's own tools give this; it is outside the project. | not met |

## 5. Limits

- 14 posts are few, and 12 of them come from another platform than Odoo. The counts show that needs exist, not how common they are.
- The absence of N2 is not proof that nobody needs it. Shopify already has this report, and two posts left out come from people who read it.
  The search engine, which is not the forums' own, may also have missed posts.
- Reddit, named in the protocol, was left out because it refuses automated reading. Ten results could not be read.
- One coder, no agreement score. Codes and verdicts were given by the assistant that also helped to build the module; the log lets a reader check them.
- No shop owner has used the module. The study says nothing about adoption or satisfaction.

## 6. What it suggests

The most useful next step for shop owners would be to join the two sides: sales and delivery times (what they ask for) with the demand that
sales do not show (what the module adds). A "notify me" list that the buyer can see would answer N5 and part of N8.
