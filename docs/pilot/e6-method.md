# E6 — usefulness study from public sources: the method

Written 2026-12-27, committed before any post was searched or read (protocol v1.2, §7 and §10; Task 11.2).
Three parts: the needs found in public posts, a comparison with commercial tools, a walkthrough of each need on the demo.

## 1. Sources

| Source | Used | How |
|---|---|---|
| Shopify Community (`community.shopify.com`) | yes | web search limited to the site, then the public topic page |
| Odoo forum (`odoo.com/forum`) | yes | web search limited to the site, then the public topic page |
| Reddit r/ecommerce, r/smallbusiness | **no** | Reddit refuses automated reading (`robots.txt`: `Disallow: /`; HTTP 403), checked 2026-12-27 |

**Deviations from the protocol, known before any post was read:** Reddit is left out. Both forums forbid robots on their own search pages, so
a general web search engine is used; its order of results can change from day to day, so every result list is saved in
`e6-search-log.csv`.

## 2. Fixed searches

Each of these eight searches is run once per source, in this order, with the same words:

1. see what customers search for in my online store
2. report of search terms with no results
3. customers search for products I do not have
4. which products should I restock report
5. demand for out of stock products customers want
6. how to know what to reorder and how much
7. track customer requests for products we do not sell
8. automatic purchase order suggestions low stock

## 3. Selection

Results are read in the order of the searches, then in the order of each list. The first **25 matching posts per source** are kept; if the
eight searches give fewer, all of them are kept and the number is reported. No search is added afterwards.

A post matches when **all** of these are true:

- it is the first message of a topic, dated 2021-12-27 to 2026-12-27;
- its author runs an online shop, or works or sets up the software for one;
- it describes not knowing (or having no way to see) **what customers search for or do not find**, or **what to restock**.

Left out: advertising and app announcements, product news, duplicates (same author and same question), tutorials, posts only about the
design of a page, and pages that cannot be read. Every result read gets a line in the log with its decision and the reason.

## 4. Codebook

One post can have several codes. A code is given only for something the author writes, not for what we suppose.

| Code | The shop owner wants to… |
|---|---|
| N1 | see what customers search for in the shop |
| N2 | see the searches that return no result |
| N3 | see the searches that lead to no click or no sale |
| N4 | have customers find products despite typing mistakes or other words |
| N5 | see the demand for products that are out of stock |
| N6 | know which products to reorder, and how much |
| N7 | turn this into purchase orders without retyping |
| N8 | record requests for products the shop does not sell |
| N9 | see a trend over time or by period |
| N0 | something else (described in words) |

`e6-needs.csv` keeps for each post: a number, the link, the date, the source, a paraphrase of one sentence, the codes. **Never a username,
never a quote of more than a few words.**

## 5. Comparison

Four tools: **Algolia** and **Doofinder** (already studied in the report), **Shopify** (built-in reports and Search & Discovery) and
**Searchanise** (made for small shops). Only their public documentation is used. Each cell cites a page and the date it was read. "Not found in the
documentation" is written when nothing was found; it does not mean that the function does not exist.

## 6. Walkthrough

One scenario on the demo data for each need that at least one post has. The verdict follows these rules:

- **met**: the owner gets the answer in Odoo or Kibana, with nothing to write or export;
- **partly met**: the answer needs an extra step, or covers only a part of the need;
- **not met**: the system does not give the answer.

A measured weakness counts: a need whose result missed its target in `docs/evaluation/results.md` cannot be "met".

## 7. Who codes, and limits

The posts are searched, read and coded by the AI assistant of the project (Claude), and the coding sheet is given to the developer to check. There is no second independent
coder, so no agreement score. People write about strong problems, so the counts show that needs exist, not how common they are. Nobody rates the
system: the study does not show that a shop owner would adopt it. Shopify Community is about another platform than Odoo.
