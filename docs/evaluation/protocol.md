# Evaluation protocol v1.4

Status: **v1 APPROVED by the supervisor on 2026-11-14** (decisions D1–D11, §11), pre-registered with the git tag
`protocol-v1` (§9). **v1.1** (2026-11-14, supervisor, decision D12) changes only how the hidden sets and the
out-of-stock set are drawn (§4); the reason and the measurements are in "Changes" at the end. **v1.2** (2026-12-12,
supervisor, decision D13) replaces the shop-owner interviews of E6 with a study of public sources (§7), because no real
shop is available; reason in "Changes". **v1.3** (2026-12-24, supervisor, decisions D14–D19) settles, before any detection
result and before the freeze, what a search is for the unsatisfied signal (§5.1), how the thresholds are chosen (§5.3),
the speed and dashboard set-up (§7) and the run rules (§8). **v1.4** (2026-12-24, decisions D20–D22; D22 is the
agent's proposal, to be confirmed by the supervisor before campaign D1) says how the scoring reads the events of a run
(§5.2) and keeps the test judgments out of the threshold choice (§5.3). The academic
supervisor's approval is the supervisor's call (D11) and is recorded below if obtained; v1.1 departs from the
specification's wording "hide 20 % of the catalog", so it may need that approval. The ESCI counts in §2 are data facts
filled from the profile (filled 2026-11-14), not decisions. The protocol changes only through a new version with an ADR
line (ADR-013).

Sources: the specification's §11 (`docs/sources/project-specification.pdf`, 25 October 2026),
`docs/ai/04_DATA_SEARCH_EVALUATION.md` §3, §4, §8, §9, §11, §12, ADR-006, ADR-012, ADR-013.

## 1. What is measured, and the targets

| # | What | How (summary) | Target (specification §11) |
|---|---|---|---|
| E1 | Search quality | NDCG@10 on English ESCI test queries: Odoo's default search, plain Elasticsearch, tuned Elasticsearch | Tuned search scores highest of the three |
| E2 | Lost-demand detection | Hide every Exact product of 20 % of the evaluation queries (v1.1, §4; the specification says "20 % of the catalog"), let virtual shoppers keep searching, check whether the report finds the hidden products | ≥ 80 % of hidden products flagged |
| E3 | Search speed | Locust, 50 virtual shoppers | Page < 1 s for 95 % of requests; Elasticsearch query < 100 ms (p95) |
| E4 | Freshness | Delay from event to Kibana; product change to search | Event < 10 s; product change < 60 s |
| E5 | Volume | REES46 replay | ≥ 10 million events; dashboards load in < 5 s |
| E6 | Usefulness (v1.2) | Public-sources study (§7): shop owners' needs coded from public posts, compared with commercial site-search analytics, each need walked through on the demo (the specification says "demo to a real shop owner, interview before and after") | The needs, their coverage and the comparison included in the report |
| E7 | Resilience (added, ADR-006) | Elasticsearch stopped for 2 minutes during a load run | No failed shopper request; search still answers |

A target that is missed is reported as missed, with the reason. Negative results are reported.

## 2. Data

- **ESCI** (Shopping Queries Dataset), `amazon-science/esci-data` at commit `7916cdf6ab75a462e77f20ab40428a10923998d5`,
  Apache-2.0. Sizes and SHA-256 pinned in `docs/setup/versions.toml`, recorded in `data/manifest.toml` by
  `uv run shop data fetch esci` (Task 2.1).
- Only `product_locale = us` and `small_version = 1` (the queries with the most complete judgments).
- Counts available for sampling, from `results/summary/esci-profile.md` (Task 2.1, 2026-11-14): `us`/`small_version = 1`
  has **20,888 train** and **8,956 test** queries, 601,354 judgments (min 8, median 16, max 188 per query; mean ≈ 20),
  482,105 distinct judged products. Label shares in that pool: E 43–44 %, S 35 %, C 4.5 %, I 17 %.
  So 300 dev + 700 test queries are 1.4 % and 7.8 % of their pools, and the catalog (§3) is about
  1,000 × 20 ≈ 20k judgments, a little fewer distinct products after overlaps.
- Synthetic enrichment (category, price, stock, vendor) is seeded and labelled synthetic wherever it appears (`04` §4);
  it never changes the relevance labels.

## 3. Seeds, query sets and catalog

**Seeds.** One base seed, **`20261025`**, stored in the slice configuration and in every `run.json`. Each random choice
uses its own stream derived from the base seed and a label (`dev-queries`, `test-queries`, `typos`, `hidden-dev`,
`hidden-test`, `out-of-stock`, `traffic-1` … `traffic-3`), so adding one random step never changes the others.
Same inputs + seed → byte-identical outputs (hash test, Task 2.3).

| Set | Rule | Used for |
|---|---|---|
| **dev** | 300 queries drawn uniformly from the ESCI *train* split (`us`, `small_version = 1`) | All relevance tuning (Task 3.5), the synonym list, the detection thresholds |
| **test** | 700 queries drawn uniformly from the ESCI *test* split, **after removing** any query whose normalized text (§6 normalization) equals a dev query's | Reported NDCG, **run once**, after the freeze (Task 8.1) |
| **test-typo** | The 700 test queries, each with one seeded typo (§6.3), same judgments | Typo robustness (FR2) |
| **catalog** | Union of all products judged (any label) for the dev + test queries | The shop's products (about 20k from the profile; exact count recorded by Task 2.3) |
| **qrels** | (query id, product id, label, gain) for dev + test | NDCG |
| **traffic pool** | dev + test queries | Virtual shoppers (Locust) |

- dev ∩ test = ∅ by ESCI split **and** by normalized text (checked by a test). The number of removed duplicates is
  recorded.
- Every judged product of every selected query is in the catalog, so NDCG is not penalised by missing products.
- **Test queries in the traffic pool** do not leak labels into NDCG **as long as no click- or popularity-based ranking
  feature is used**. If one is ever added, NDCG runs must disable it or exclude test-query traffic, with an ADR.
- **Synonyms** (FR2, Task 3.6): the starter synonym list is built only from dev queries and general vocabulary, never
  from test queries; it is frozen with the configuration and its size is reported.

## 4. Hidden sets and out-of-stock set (v1.1)

- A hidden set is made of **hidden queries**: for each chosen query, **every** product that is its Exact (E) match is
  hidden. Demand is lost when the shop has nothing that matches what was asked for; one missing product among several
  exact matches loses nothing (see "Changes").
- Two **disjoint** hidden sets, each built from 20 % of its own query set, stratified by category (the category of a
  query is the most frequent category of its E products; proportional shares, largest remainder):
  - **hidden-test** — from the **test** queries (140 of 700), for the reported detection result;
  - **hidden-dev** — from the **dev** queries (60 of 300), for choosing the signal thresholds (§5.3). A dev query that
    shares an E product with hidden-test is not drawn, so no product is in both sets.
- Measured on the slice (Task 2.3b, `results/summary/enrichment-report.md`): hidden-test 1,081 products (5.4 % of the
  catalog), hidden-dev 508 (2.6 %); every hidden query has all its E products hidden.
- **Out-of-stock set:** 10 % of the products in neither hidden set start with zero stock, drawn among the E products
  of queries that are not hidden (products nobody searches for could never show the out-of-stock signal), for FR3
  and the out-of-stock signal.
- All sets are written by the slice builder (Task 2.3b) and recorded with their hashes.

## 5. Lost-demand detection (E2)

### 5.1 Signals

Defaults from `04` §8.2; thresholds are module settings, chosen on the dev campaign (§5.3) and frozen.

| Signal | Definition |
|---|---|
| Zero-result query | ≥ *a* searches with 0 results for the same normalized query, from ≥ 2 distinct sessions, in the window (default *a* = 3) |
| **Unsatisfied query** (approved, D1) | Searches with results but no click or add-to-cart carrying the same `search.id` within 120 s: count ≥ *b*, unsatisfied rate ≥ *r*, ≥ 2 distinct sessions (defaults *b* = 5, *r* = 0.6). **A search is its first page** (v1.3, below) |
| Out-of-stock demand | Per product: `1·views + 2·clicks + 5·add_to_cart ≥ c`, ≥ 2 distinct sessions, and current stock ≤ 0 (default *c* = 10) |

**A search is its first page (v1.3, D14).** The shop logs one `search` event, with its own `search.id`, for every result
page viewed. Only page-1 searches are counted, or a shopper who reads three pages would count as three searches. A later
page belongs to the latest page-1 search of the same session and query before it. A click or add-to-cart carrying the ID
of any of these pages, within 120 s of that page, answers the search. Count = unsatisfied page-1 searches; rate =
unsatisfied / page-1 searches with results; sessions = the sessions of the unsatisfied ones. The job has worked this way
since Task 6.1b (`04` §8.2).

**Why the unsatisfied signal was added.** In a 20k-product catalog, a search for a hidden product almost always still
returns *other* products (the same words appear in many titles), so it rarely produces zero results. With the
zero-result signal alone, recall on the hidden set would be close to 0 by construction, and the 80 % target could not be
met whatever the quality of the system. A shopper who looks for a product that is gone typically gets results but does
not click or buy: that is the signal to detect.

### 5.2 Detection rule and metrics

- A hidden product *p* is **detected** if at least one query *q* with label(*q*, *p*) = E appears in the lost-demand
  report (zero-result list, or unsatisfied list if approved). Only hidden products searched at least 3 times during the
  run count (the denominator).
- **Recall** = detected hidden products / hidden products searched ≥ 3 times (target ≥ 0.8).
- **Precision** = reported queries that target a hidden or out-of-stock product (label E) / all reported queries.
- **Excess flags** (from the negative control, §5.3): flags in the test campaign minus flags in the control campaign,
  per hour of traffic. It separates "the product is missing" from "the ranking is poor".
- **Time to detection:** recall after *t* minutes (*t* = 5, 10, … 45) and the median number of searches for a hidden
  product before it is first flagged. Computed by running the detection over growing windows [start, *t*] of the same
  events: no extra traffic.
- Secondary: recall of the out-of-stock signal on the out-of-stock set.
- Misses are listed with their reason (not searched enough, query normalised differently, below a threshold).

**How the scoring reads a run (v1.4).** `uv run shop eval detection` runs the detection code of the module on the events:

- **Window (D20):** only the events of the run (its run ID), from its start to the end of its run time, not the 7-day
  window of Odoo's job. Restoring the database does not remove events from Elasticsearch, so a 7-day window would mix the
  campaigns. The last visits, which end after the run time, are left out.
- **Over time:** each point *t* is the detection over [start, *t*], every 5 minutes. A product counts at *t* if it was
  searched at least 3 times by then, so a 20-minute run compares with another run's point at 20 minutes. The first report
  of a product is known to one step of 5 minutes; its median covers the products reported at least once.
- **Typos (D21):** a reported text that is no query of the pool is a wrong flag, and the number of them is reported.
  Likewise only searches of exactly the normalized query count towards the 3 searches: the events hold what was typed, not
  what was meant.
- **Query text:** queries are compared as the shop logs them (masked, cut at 200 characters, normalized), so the reason
  "normalised differently" can only come from a typo, which cannot be told apart from another query.

### 5.3 Campaigns

All campaigns: baseline snapshot restored, Locust `detection` profile (50 users, Zipf popularity over the traffic pool),
lost-demand job over a window covering the run, report exported, hidden set reverted (`uv run shop eval hide --revert`).

| Campaign | Hidden | Shopper model | Seed | Length | Purpose |
|---|---|---|---|---|---|
| D1 dev | hidden-dev | default | traffic-1 | 45 min | Choose *a*, *b*, *r*, *c* (grid and rule below, v1.3), then **freeze** them |
| D2 control | none | default | traffic-1 | 45 min | False alarms with nothing missing (precision baseline) |
| D3 test | hidden-test | default | traffic-1 | 45 min | **Reported** recall, precision, excess flags, time-to-detection curve |
| D4–D5 seeds | hidden-test | default | traffic-2, traffic-3 | 20 min | Spread across simulation randomness |
| D6 noisy shoppers | hidden-test | noisy variant | traffic-1 | 20 min | Robustness to the click model |

**Choice of the thresholds (v1.3, D15), fixed before D1 is run:**

- **Grid:** *a* ∈ {2, 3}, *b* ∈ {3, 4, 5}, *r* ∈ {0.5, 0.6, 0.7} together (18 combinations), and *c* ∈ {5, 10, 15}
  separately. The 2 distinct sessions and the 120 s stay fixed. Every combination is computed from the same D1 events:
  no extra traffic.
- ***a*, *b*, *r*:** the best F1 = 2·P·R / (P + R), with the recall R (over hidden products) and the precision P (over
  reported queries) of §5.2, on hidden-dev. Ties: the higher precision, then the higher *b*, *r* and *a*, in that order.
- ***c*:** the best F1 of the out-of-stock signal on the out-of-stock set (R = flagged products of the set / products of
  the set that received at least one view, click or add-to-cart in the run; P = flagged products that are in the set /
  all flagged products). Ties: the higher *c*. The signal requires a stock of 0, so P is expected to be high whatever
  *c* is, and the rule may simply favour the lowest value: the results at all three values are reported.
- The whole grid is reported, not only the chosen row, with the number of hidden queries that count. That number is
  small (60 hidden dev queries, many of them rarely searched under Zipf popularity), so the choice is uncertain (§10).
- **Test queries in D1 (v1.4, D22):** the traffic of D1 contains the test queries too, and judging a flag needs the labels
  of its query. The test judgments stay closed until the freeze, so a reported test query is set aside in D1: neither
  right nor wrong, and counted. From D2 on, after the freeze, every reported query is judged.
- The supervisor approves the chosen values at the freeze (Task 8.1); they are recorded in ADR-010.

- The **noisy variant** flattens click attractiveness (E 0.4, S 0.25, C 0.15, I 0.10, unjudged 0.10) and adds 5 %
  random clicks: shoppers who sometimes click on anything, so "no click" is a weaker signal.
- D4–D6 are compared with D3's recall at 20 minutes (from the time-to-detection curve), so all lengths match.
  Reported: D3 at 20 and 45 minutes; min, mean and max over D3–D5 at 20 minutes; D6 at 20 minutes.
- Total about 3 h 15 min of traffic in Milestone 8, as separate runs of at most 45 min.

## 6. Search quality (E1)

### 6.1 Metric

- **Gains:** E = 1.0, S = 0.1, C = 0.01, I = 0, the ESCI benchmark convention: `ranking/train.py` (`esci_label2gain`)
  and the `trec_eval` NDCG mapping in `ranking/prepare_trec_eval_files.py` at the pinned commit (checked 2026-11-14).
- **NDCG@10:** `DCG@10 = Σ_{i=1..10} gain_i / log2(i + 1)`; `IDCG@10` from the ideal ordering of the query's judged
  products; NDCG@10 = DCG@10 / IDCG@10 (queries with IDCG = 0 are excluded and counted). Unjudged results count as 0.
- Also reported: **judged@10** (share of top-10 results that are judged) and **condensed NDCG@10** (unjudged results
  removed from the ranking before scoring, Sakai 2007) as a check that unjudged results do not change the order of the
  engines.
- **Normalization** of query text for duplicate removal and breakdowns: the same as the module's (`04` §8.1: NFKC,
  case-fold, trim, collapse whitespace, strip surrounding punctuation).

### 6.2 Engines and modes

- **Engines:** `odoo` (Odoo's native shop search), `es_plain` (Elasticsearch, default analysis, no tuning), `es_tuned`
  (the frozen configuration). Extra rows if built: `es_tuned_stock`, `hybrid` (FR13).
- **Modes:** `http` through the real `/shop` page (what shoppers see; **used for every reported number**); `direct`
  Elasticsearch only (fast tuning loop on dev). A consistency check compares both modes on dev.

### 6.3 Typo robustness

`test-typo`: for each test query, one edit in one word of ≥ 4 letters (swap, delete, duplicate, keyboard-neighbour
replace; the same model as the shoppers, `04` §9), seeded (`typos`); queries without such a word stay unchanged and are
counted. Reported: NDCG@10 per engine on `test-typo`, and the drop from `test`.

### 6.4 Breakdowns (where tuning helps, and where it does not)

NDCG@10 per engine on these subsets of `test` (sizes reported; subsets under 30 queries reported as indicative only):

- query length: 1–2 words, 3+ words;
- number of Exact products: 1, 2–5, 6+;
- **vocabulary mismatch** (synonyms, e.g. "hat" for a "headwear" product): queries where no Exact product's title shares
  a content word with the query after normalization (stop words removed, simple plural folding). Synonyms (Task 3.6) and
  semantic search (FR13) are expected to help here; this subset measures it on real ESCI data, without inventing
  synonym variants from the system's own list.

### 6.5 Statistics

- Mean NDCG@10 per engine with a 95 % bootstrap confidence interval (10,000 resamples, seeded).
- Pairwise engine differences (`es_tuned`–`es_plain`, `es_tuned`–`odoo`, `es_plain`–`odoo`): mean difference with its
  95 % bootstrap interval (effect size) and a paired randomization test (10,000 permutations, seeded), **Holm-corrected**
  over the three comparisons. Extra rows and breakdowns are descriptive (intervals only, no new claims).
- No claim of "higher" without the interval and the corrected test.

## 7. Speed, resilience, freshness, volume, usefulness (E3–E7)

- **Speed (E3):** baseline restored; **4 Odoo workers** (`01` §5.3, `standard` profile; v1.3, D16) and order e-mails sent
  in the background (`sale.async_emails`), both recorded in `run.json`; 2-minute warm-up; Locust `speed`
  profile: 50 users, spawn rate 5/s, 10 minutes, search-heavy mix; three repetitions (mean and range). Search-page
  p50/p95/p99 and failure rate (Locust); `took_ms` p95 from the run's search events. Machine and RAM profile recorded.
  Before the freeze, one round of speed fixes is allowed (v1.3, D16) if the ranking does not change: the dev-set
  rankings before and after must be identical. After it, a missed target is reported as missed.
- **Resilience (E7):** a fourth speed run in which Elasticsearch is stopped at minute 5 and started at minute 7.
  Reported: failed requests (target 0), page p95 before, during and after the outage, time until the circuit breaker
  closes again, and that searches during the outage were answered by Odoo's own search (events or logs).
- **Freshness (E4):** events — 200 probe searches with unique tokens (`traffic = probe`), poll Elasticsearch every
  200 ms, delay = found time − `@timestamp` (same host clock); p50/p95/max, and "visible in Kibana" = that delay + the
  dashboard refresh interval (5 s). Products — 30 stock or price changes through the Odoo API; poll shop search until
  visible; p50/p95/max.
- **Volume (E5):** REES46 replay until `source: rees46` holds ≥ 10 M events; ingest throughput, store size, heap; load
  the Volume and Demand-by-category dashboards 5 times over 30 days of data; time until all panels render (automated if
  feasible, otherwise a stopwatch on a screen recording; the method is stated). v1.3 (D17): the other dashboards are
  measured the same way and reported as extra rows; the target stays < 5 s, Kibana's start-up included; panels may be
  made cheaper before the freeze if they still show the same information. The replayed events are dated 2026-12-17: the
  loads are measured before 2027-01-10 over the last 30 days, later over a fixed 30-day range that contains them.
  v1.3 (D18): the replay of 2026-12-17 (`replay-20261217T032659Z`) is the volume run. It is not repeated although its
  working copy was marked as changed; `results.md` lists this as a deviation (§8).
- **Usefulness (E6, v1.2):** a study of public sources (Task 11.2), in `docs/pilot/`, in three parts:
  1. *Needs.* Public posts in which owners of small online shops describe not knowing what customers search for and
     do not find, or what to restock. Sources: the Odoo forum, the Shopify Community, and Reddit r/ecommerce and
     r/smallbusiness. The search terms, the date window (the last 5 years) and the selection rule (the first 25
     matching posts per the fixed search, duplicates and vendor advertising excluded) are written in
     `docs/pilot/e6-method.md` before any post is read. Each post is coded into one or more needs with a short
     codebook; the coding sheet keeps the link, the date and a paraphrase, never a username or a long quote.
  2. *Comparison.* What three to four commercial site-search analytics tools offer a shop owner, from their public
     documentation (for example zero-result reports, search analytics, demand signals), set against what the module
     offers on the free stack. Each row cites the documentation page and the date it was read.
  3. *Walkthrough.* For each coded need, a scenario on the demo data with a screenshot: met, partly met or not met.
  Reported: the needs with their frequency and coverage, the comparison table, and the limits (§10). There are no
  ratings: nobody can give them.

## 8. Runs and reproducibility

Every campaign: restore the baseline snapshot; write `results/<run-id>/run.json` (kind, git SHA and dirty flag,
command, frozen configuration or its hash, seeds, versions, data checksums, machine, start and end); keep raw outputs in
`results/<run-id>/` (git-ignored); write the summary to `results/summary/` (committed); report in
`docs/evaluation/results.md`. Before any number goes into the report: the run folder exists, the command re-runs from a
clean checkout of that SHA, the data checksums match `data/manifest.toml`, and the table or figure is generated by a
committed script. Numbers are never edited by hand.

**Clean commit (v1.3, D18):** a reported campaign runs on a working copy without changes (`run.json` not marked dirty).
Untracked files count as changes. The one exception is the volume run (§7), reported as a deviation.

**Baseline (v1.3, D19):** the snapshot of 2026-11-15 (`baseline-catalog`) is older than the event, detection and restock
features. Before D1 it is restored once, the module is upgraded, the shop is configured, the product index is rebuilt
and a new baseline is saved; every campaign restores that one. The demo database is saved first.

**Freeze rule (Task 8.1, tag `m8-freeze`):** the configuration (analyzers, synonyms, boosts, signal thresholds from D1,
shopper models) is frozen and tagged before the test-set run and campaigns D2–D6. A change after the freeze means a new
freeze and new runs, all reported. The tools refuse to hide hidden-test, and to score D2–D6, without that tag.

## 9. Pre-registration

- After approval, the protocol is tagged **`protocol-v1`** in git: the method is provably fixed before any test result.
  Each later version gets its own tag on the commit that approves it (`protocol-v1.1`, `protocol-v1.2`, `protocol-v1.3`).
- Every analysis script (NDCG, statistics, breakdowns, detection metrics, time-to-detection) is written, tested and run
  on **dev** data before the first test run.
- `docs/evaluation/results.md` lists every deviation from the tagged protocol, with its reason.

## 10. Threats to validity

- ESCI labels reflect Amazon's catalog and judges; our catalog is a 20k slice of it, and every product is judged for
  some query (fewer unrelated "distractor" products than a real shop).
- Odoo's native ordering is not relevance-based by design, so the `odoo` row is a baseline, not a competitor.
- Virtual shoppers are a simulation (Zipf popularity, typo and click models): detection depends on that model. D4–D6
  measure how much.
- The vocabulary-mismatch subset is found by a word-overlap rule, which misses some synonyms and includes some
  non-synonyms.
- Prices, stock, categories and vendors are synthetic.
- Hidden queries (v1.1) assume a shopper is satisfied by any Exact product. Hidden-test covers 5.4 % of the catalog,
  not the specification's 20 %, and 14 % of the traffic pool's queries target hidden products during campaign D3.
- The thresholds are chosen on few hidden dev queries (v1.3, §5.3), so another traffic sample could choose others. A
  hidden product counts from 3 searches, but a query with results cannot be reported below *b* unsatisfied searches: a
  high *b* limits the recall whatever the system does.
- One laptop: speed numbers depend on the machine and the RAM profile, which are recorded.
- REES46 is replayed from 2019 data at high speed; it tests volume, not shopper behaviour.
- E6 (v1.2) uses public posts, not an interview: it shows that the needs exist and whether the module answers them,
  not that a shop owner finds it useful or would adopt it. Posts that people chose to write over-represent strong
  problems, and the coding is done by the developer alone (the codebook and every coded post are published so a reader
  can check them).

## 11. Decisions to approve

| # | Decision | Recommendation |
|---|---|---|
| D1 | Add the **unsatisfied-query signal** to the detection rule | Yes (§5.1) |
| D2 | Query set sizes | dev 300 (train split), test 700 (test split, duplicates of dev removed) |
| D3 | Base seed and derived streams | `20261025`, one stream per random step (§3) |
| D4 | Catalog = all judged products of dev + test | Yes |
| D5 | Two disjoint hidden sets (dev for thresholds, test for the result), 20 %, stratified, E-targets only | Yes |
| D6 | Detection campaigns D1–D6 (negative control, seeds, noisy shoppers; ~3 h 15 min) | Yes |
| D7 | Test queries in the traffic pool, with no click-based ranking feature | Yes |
| D8 | Reported NDCG from `http` mode; typo set, breakdowns, condensed NDCG, Holm correction | Yes |
| D9 | Resilience run (E7) and structured interview ratings | Yes (the interview ratings are dropped in v1.2, D13) |
| D10 | Pre-registration tag `protocol-v1` | Yes |
| D11 | Who approves | The supervisor; the academic supervisor too if required |
| D12 (v1.1) | Hidden sets by query (all E products of 20 % of each set's queries), out-of-stock set among searched products | Option B2, chosen by the supervisor 2026-11-14 (options in "Changes") |
| D13 (v1.2) | E6 by a public-sources study (needs from public posts, commercial comparison, walkthrough) instead of the two interviews | Chosen by the supervisor 2026-12-12 (options in "Changes") |
| D14 (v1.3) | A search is its first page, for the unsatisfied signal | Yes (§5.1) |
| D15 (v1.3) | Threshold grid and selection rule, fixed before campaign D1 | Yes (§5.3) |
| D16 (v1.3) | Speed with 4 Odoo workers; one round of fixes that leave the ranking unchanged, then report a miss | Yes (§7) |
| D17 (v1.3) | Dashboards: target kept, all of them measured, cheaper panels allowed, fixed range after 2027-01-10 | Yes (§7) |
| D18 (v1.3) | Reported runs on a clean commit; the 10.2M replay kept as a stated deviation | Yes (§7, §8) |
| D19 (v1.3) | New baseline snapshot built from `baseline-catalog` | Yes (§8) |
| D20 (v1.4) | Detection scored on the events of the run only, not on the job's 7 days | Yes (§5.2) |
| D21 (v1.4) | A reported typo is a wrong flag, counted separately as well | Yes (§5.2) |
| D22 (v1.4) | In D1, reported test queries are set aside: no test judgment helps to choose a threshold | Yes (§5.3); to be confirmed |

## Approval

| Date | Approved by | Decisions | Notes |
|---|---|---|---|
| 2026-11-14 | The supervisor (student developer) | D1–D11, all as recommended | After the review that added §5.3 campaigns, §6.3–6.5, E7, §9 |
| 2026-11-14 | The supervisor (student developer) | D12 (v1.1), option B2 | Before any detection result; see "Changes" |
| 2026-12-12 | The supervisor (student developer) | D13 (v1.2) | Before any E6 work; see "Changes" |
| 2026-12-24 | The supervisor (student developer) | D14–D19 (v1.3) | Before any detection result and before the freeze; see "Changes" |
| 2026-12-24 | The supervisor (student developer) | D20–D21 (v1.4) | Before any detection result; see "Changes" |
| — | Academic supervisor | — | Not needed (supervisor, 2026-12-12): the specification is the student's own document and the professor supervises the project; v1.1 and v1.2 depart from its wording ("20 % of the catalog"; "demo to a real shop owner") and the report says so |

## Changes

### v1 → v1.1 (2026-11-14, Task 2.3b, before any detection run)

**What v1 said:** two hidden sets of 20 % of the catalog each, drawn product by product among the E-targets of the
traffic pool; out-of-stock set drawn among all products in neither hidden set.

**Why it could not work (measured on the 2.3a slice, 2026-11-14):** the catalog has 19,869 products and 8,824
E-targets; 8,786 of them are the E match of exactly **one** query, and a query has a median of 7 E products. Hiding
3,974 E-targets at random (three draws) left only 52–71 of the 1,000 queries with no E product at all, and only about
**3 %** of the hidden products were the target of such a query. Every other query still shows exact matches, the
shopper clicks one, and neither the zero-result nor the unsatisfied signal can fire: recall would be about 3 % whatever
the system does, the same trap §5.1 describes for the zero-result signal alone. In the same draws the two hidden sets
used 7,948 of the 8,824 E-targets, so the out-of-stock set (drawn among all remaining products) would hold about 88
products anyone searches for.

**Options considered:** A — keep v1 (recall ≈ 3 % by construction); B1 — hide all E products of test queries until
20 % of the catalog is hidden (≈ 441 of 700 test queries; ≈ 44 % of the traffic pool searching for missing products);
**B2 — hide all E products of 20 % of each set's queries** (≈ 6.5 % of the catalog for hidden-test). The supervisor
chose **B2**: it keeps the specification's target (≥ 80 % of hidden products flagged) and a plausible share of lost
searches, and changes the hidden share of the catalog (5.4 % instead of 20 %), which is reported (§10).

### v1.1 → v1.2 (2026-12-12, before any E6 work)

**What v1.1 said (E6):** an interview with a real shop owner before the work (Task 1.6) and after a demo (Task 11.2),
with five 1–5 ratings asked both times.

**Why it changed:** no real shop is available to the project (supervisor, 2026-12-11), so neither interview can take
place. Nothing had been collected: no guide was used, no notes exist.

**Options considered:** A — drop E6 and report it as not done; B — the developer rates the module alone (biased, adds
nothing); **C — a public-sources study**: shop owners' own words from public posts, a comparison with commercial tools
from their documentation, and a walkthrough on the demo. The supervisor chose **C**: it keeps an outside view of what
shop owners need, uses free public data, and can be checked by a reader. It cannot show satisfaction or adoption, which
is stated in §10.

### v1.2 → v1.3 (2026-12-24, Task 8.0a, before any detection result)

No detection campaign has been run and no search-quality score has been computed on the test queries, so nothing below could be fitted to a result.

| What v1.2 said | What v1.3 says | Why |
|---|---|---|
| Unsatisfied: "the same `search.id`" (§5.1) | A search is its first page; its later pages belong to it | Each result page is its own event with its own ID: paging would count one search several times. Already how the job works (Task 6.1b) |
| Thresholds: "grid over a few values, best F1" (§5.3) | The values, the F1, the ties and what is reported | Fixed before the data exists, the choice cannot be steered |
| "Odoo workers set for load tests" (§7) | 4 workers, recorded in the run | The informal runs did not record the number of workers, so they cannot be compared safely |
| Two dashboards, 30 days (§7) | All dashboards, the range fixed after 2027-01-10 | The informal reading also missed the target on a third one; the replayed events leave "last 30 days" in mid-January |
| Runs recorded with a dirty flag (§8) | Reported runs need a clean commit, the volume run excepted | The replay was marked dirty; repeating it would cost time and disk for the same count |
| "Baseline snapshot restored" (§5.3, §7) | A new baseline built from the old one | The old one is older than the features to be measured |

### v1.3 → v1.4 (2026-12-24, Task 8.0c, before any detection result)

Found while the scoring was built, before any campaign has been run.

| What v1.3 said | What v1.4 says | Why |
|---|---|---|
| "Lost-demand job over a window covering the run" (§5.3) | The job's detection code, on the events of the run only | The job looks back 7 days: D1's events would count in D3 |
| Precision over "all reported queries" (§5.2) | The same; a reported typo is wrong, and shown separately | Guessing the query a typo meant would flatter the result |
| D1 chooses the thresholds with that precision (§5.3) | Reported test queries are set aside in D1 | 700 of the 1,000 queries of the traffic are test queries: judging their flags would use test labels for tuning (§3) |
