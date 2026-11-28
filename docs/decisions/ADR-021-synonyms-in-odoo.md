# ADR-021 — Synonyms managed in Odoo, with typed words ranked first

- Status: Proposed (2026-11-27, agent, Task 3.6; plan accepted by the supervisor: "go as the recommendations",
  after a deeper review that asked to mitigate over-broad rules)
- Date: 2026-11-27
- Source: `docs/ai/05_ROADMAP.md` Task 3.6; `docs/ai/01_ARCHITECTURE.md` §6.3; `04` §5–6; protocol §3

## Context
FR2 asks the search to understand synonyms, managed by the shop's administrator. The index's search analyzer
already reads an Elasticsearch synonyms set at search time (`synonym_graph`, `updateable`), so a rule can work
without reindexing (Task 3.1). Checked on the cluster before the design (throwaway resources, 2026-11-27):

- the analyzer applies synonyms **before** stemming, so a rule matches only the forms it lists ("sneakers,
  trainers" does not expand "trainer"); moving synonyms **after** stemming matches every form but merges unrelated
  words ("trainers" is stemmed to "train": a toy train would bring sneakers);
- Elasticsearch accepts nearly any text as a rule ("=>" was stored as a rule);
- with a rule "laptop, pc" and no countermeasure, a search for "pc" listed the laptops **first** (the rarer word
  scores higher): a broad rule can push the products the shopper asked for down the list.

## Decision
1. **Odoo is the source of truth** (`lost_demand.synonym`, Website › Configuration › Search synonyms, Settings
   group only). Saving a rule never calls Elasticsearch: a pre-commit callback triggers the product sync job of
   Task 3.2, which compares Odoo's active rules with the set and replaces the whole set when they differ (atomic;
   also repairs a lost set; never raises; retried every minute while Elasticsearch is down). Settings shows the
   rule count and the last sync state.
2. **No analyzer change, no rebuild**: Odoo sends each term with its simple singular or plural form; the form
   shows the exact line sent ("Sent to search").
3. **Rules are validated in Odoo** with clear messages (two terms at least for "same meaning", reserved
   characters, a letter or digit in every term, length, duplicates, at most 10 terms per list).
4. **Typed words rank first, for every rule** (revised 2026-11-28, supervisor: "option A, ... works globally"). A
   search that contains a word of an active rule (`services/synonyms.py`, `match_rules`) is ranked in tiers
   (`services/query_builder.py`, `_ranked_by_tier`): products whose name has the whole search in exact forms, then the
   same with a rule word replaced by its synonym, then the rest; by score within each tier. Every other search keeps
   exactly its own query (`TUNED_V1`). Exact forms, because the stemmer merges unrelated words ("trainers" and
   "train"); the whole search, because one rule word must not outweigh the others ("television stand"); small words
   ("for") do not count; what is found never changes, only the order. A first version (a bonus on stemmed words,
   `TUNED_V2`) was removed: the manual test showed toy trains above sneakers for "trainers".
5. **A starting list of 20 rules** of everyday vocabulary, installed as editable data (`noupdate`); ambiguous words
   are one-way. It is not independent of the dev queries (correction in `docs/evaluation/experiments.md`); no test
   query was used.
6. **Only the shop's database writes to the shop's Elasticsearch** (`serves_the_shop`): Odoo runs the scheduled jobs
   of every database it owns, so the throwaway `shop_test` was replacing the live synonyms set during module tests.

## Consequences
- A rule works within seconds of saving (cron trigger, then Elasticsearch reloads the analyzers by itself).
- A product whose name lacks a typed word (only its description has it) ranks with the rest for such a search.
- The tiers compare names only and rely on the simple English word forms.
- Synonym-expanded words get no typo tolerance (Elasticsearch does not apply fuzziness to them).
- The plural helper is simple English and can produce a harmless non-word (it is shown to the administrator).
- The starting list is frozen with the configuration (Task 8.1); its size (20) is reported.

## Revisit when
The catalogue or language changes, a rule's effect is disputed (a per-rule match preview would help), or the
speed campaign shows the tiers are too costly.
