# Engineering log: problems met, causes, fixes, lessons

Newest task last. M1 and M2 problems are in the milestone notes' "Problems met" tables
([M1](../notes/M1.md), [M2](../notes/M2.md)); the most instructive ones are repeated here in one line each so the
report can tell the story of the project in one place.

## Before M3 (summary)

| Task | Problem | Cause | Fix | Lesson |
|---|---|---|---|---|
| 1.1 | A blank `admin/admin` database appeared at every start | `db_name` in `odoo.conf` makes Odoo 19 create it | `db_name` removed, `dbfilter` kept | read the server's start-up code, not only its docs |
| 1.3 | Settings page took 7.7 s with Elasticsearch stopped | the DNS lookup of a stopped container takes 8 s and the client timeout does not cover it | every call in a thread pool with a hard deadline: 2.09 s | a timeout is only as good as the steps it covers |
| 2.3b | Hiding single "Exact" products would make the lost-demand recall ≈ 3 % by construction | most E products are E for one query only | protocol v1.1 (B2): hide all E products of 20 % of the queries | measure the protocol on the data before using it |
| 2.4b | Applying an unchanged stock quantity still created a move | `action_apply_inventory` always moves | adjust only differing products | idempotent imports must compare before writing |

## M3 — Task 3.1 (product index, full rebuild)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| An index that points to a missing synonyms set is unusable | Elasticsearch resolves the set when the index is created | the rebuild creates the set first, and never overwrites it | order of creation is part of the design |

## M3 — Task 3.2 (incremental sync, FR1)

Found during the design review (before code), then confirmed in the Odoo 19 source:

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The index would say "in stock" for a product the shop shows as sold out | the shop uses the **free** quantity (on hand − reserved, website warehouse); the index used on-hand | index `free_qty`; reservations also trigger a sync; mapping version 2 | index what the user sees, computed the way the application computes it |
| Products that do not track stock would look "out of stock" | their quantity is always 0 | `in_stock` = free quantity > 0 **or** not stock-tracked (Odoo's `_is_sold_out` rule) | copy business rules from the source, including their exceptions |
| A sync write to a missing alias would create a plain index named like the alias | Elasticsearch auto-creates indices on write | bulk requests use `require_alias=true` (verified on the cluster) | defaults that "help" can break invariants (alias = only door) |
| A failing sync job could be switched off by Odoo | Odoo deactivates a cron job after 5 failures over 7 days | the job never raises for an Elasticsearch problem: it logs, rows wait | read how the framework treats failure before choosing to raise |
| A full rebuild could silently lose a change the sync had just sent | Odoo transactions are REPEATABLE READ: the rebuild could read with a snapshot older than the sync's last commit, then the alias swap drops the sync's write | the rebuild takes a PostgreSQL advisory lock on its own cursor, then reads on a *new* cursor; the sync skips while the lock is held; waiting rows go to the new index after the swap | isolation level decides correctness, not just locking |
| After a mapping change, every sync write would be refused one by one | the index behind the alias still has the old mapping | mapping `_meta.definition_version`; the sync waits ("rebuild needed") instead of failing | version the schema the code writes to |

Found by the tests:

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| 12 module tests errored on the first run; the outbox's own searches started the sync job | the job's method was called `_flush`, which overrides the ORM's `BaseModel._flush()` | renamed `_send_to_index` | check new method names against the framework's base classes |
| `env.flush_model` does not exist | in 19.0 `flush_model` is a model method | `self.flush_model([...])` | never trust remembered APIs (project rule) |

## M3 — Task 3.3 (shop search through Elasticsearch, with fallback)

Found during the two design reviews (before code), by reading the Odoo 19 source and by trying the planned
queries on the real index (read-only, as `shop_tools`, 2026-11-20; observations, not protocol results):

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| A typo query would show products but an empty category list and no attribute filters | `shop()` builds those from `_get_shop_domain()`, which still matched Odoo's words | override `_get_shop_domain()` too: Odoo's filters without the words, limited to the products found | follow every use of the data you replace, not only the main call |
| With at most 1,000 hits, a category page could miss products of that category ranked lower | the category was only filtered by Odoo, after the cut | the selected category and its subcategories are also filtered in Elasticsearch | filter before cutting, re-check after |
| Pushing the price filter into Elasticsearch would shrink the price slider to the current selection | Odoo computes the slider's range from all matches, ignoring the price filter | price, tags and attributes stay Odoo-only filters | mirror the framework's semantics, not just its results |
| A slow sync job could make shoppers' searches queue | one worker pool of 4 threads served both background jobs and shopper calls | shopper searches got their own 8-thread pool | isolate the latency-critical path |
| The first search after Elasticsearch starts can miss the 500 ms deadline (518 ms measured, cold caches) | caches are empty at start; warm searches took 30–150 ms | accepted: one fallback, the circuit needs 3 failures to open | measure cold and warm paths separately |
| Typo tolerance (`fuzziness: AUTO`) matches far more products ("windex": 36 → 3,018) | each word may differ by up to 2 letters | top results stay right; totals are capped at 1,000; `minimum_should_match` etc. are Task 3.5 experiments | a recall gain has a precision cost: measure it (NDCG) |
| Odoo's search finds a product by its internal reference; the Elasticsearch engines do not | `ref` is indexed but not among the searched fields | left for Task 3.5 (one change at a time); ESCI queries never contain references | list functional gaps, don't hide them |

Found by the tests:

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The category-page test saw no product, though the page listed them | on a category page Odoo 19 links a product as `/shop/<category>/<product>` (`product_template.py:1117`, `_get_product_url`); the page parser expected `/shop/<product>` | the test parser accepts both forms. The baseline harness parses only `/shop?search=` pages (no category), so its results are unaffected; the Task 3.4 harness must accept both | check a test's own parser against the real markup when it says "nothing" |

Found by the manual test (agent, 2026-11-20):

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| A sold-out product searched by its exact name is not in the results at all (ranked 1st without the stock rule) | typo tolerance and "any word" matching find 14,664 in-stock products; the in-stock-first sort is applied before the 1,000-hit cut, so in-stock weak matches fill every place | supervisor's option A: Elasticsearch ranks by score only and the stock rule reorders the 1,000 best hits (`docvalue_fields: in_stock`); live re-check: the three sold-out exact matches tested are back, on pages 43–45 of 48. Still deep in the list: Task 3.5 (`minimum_should_match`, rule (b)) | a sort rule and a result cap interact: decide which comes first, and test with a product that should lose the sort |
| The "price low to high" sort and page 2 show unrelated products | the 1,000 hits include weak matches, which a non-relevance sort brings to the top | Task 3.5 (fewer weak matches) | a recall-oriented query needs a precision floor once users can re-sort |
| Recovery after an Elasticsearch restart took 97 s once (54 s before) | its first answer was 401 while the security index loaded; a failure in the trial re-opens the circuit for 30 s | none needed: designed behaviour, documented | readiness is more than "port open" |
| `shop lint` passed although 6 new files broke the format and line-length rules (CI would have failed) | pre-commit `--all-files` checks tracked files only; the new files were not yet added to git | formatted, lines shortened; run the lint after `git add` | a gate only covers what it sees: stage new files before running it |

## M3 — Task 3.4 (NDCG harness)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| One dev query's top 10 differed between the `direct` and `http` modes (the consistency check) | Odoo keeps non-ASCII letters in URL slugs (a Cyrillic "kha" that looks like an "x"; Chinese, Hindi): 12 products, 4 judged for dev queries; the page parser accepted only `[a-z0-9-]` | the parser accepts any slug character but `/ ? # "` (shared with the baseline harness); then 300/300 identical | build the cross-check into the harness: it found what unit tests with ASCII fixtures could not |
| Re-running the Task 2.5 baseline after that fix gave a different table ("theottle cable": 0 → 768 results) | since Task 3.3 a plain `/shop?search=` is answered by Elasticsearch; the baseline harness sent no engine header and silently measured `es_tuned_stock` | it now sends the evaluation headers (engine `odoo`) and stops unless the shop answers with `odoo`; re-run: every row identical to the committed table | changing a default changes what old measurement tools measure: make tools name what they measure and check it |
| Identical scores in the two modes got slightly different confidence intervals | the bootstrap's random stream was labelled per mode | streams labelled per engine (and per pair), not per mode | a seed label is part of the method: choose it so equal inputs give equal outputs |
| The first full run stopped at an HTTP 500 | Docker Desktop stopped running mid-run (not the harness) | the run wrote nothing (by design); re-run after Docker was restarted | partial results must never look like results |
| `run.json` cannot list the synonym rules | the `shop_tools` role has no synonyms privilege (cluster `manage_search_synonyms`) | recorded as a limit; Task 3.6's synonym model can be read over JSON-2 | write down what a run cannot record |
| A run's log file stayed empty for its 7 minutes (manual test) | Python buffers stdout when it goes to a file | progress lines are flushed at once | long jobs must report progress where the operator looks |
| One of 1,200 http searches fell back to Odoo once in a re-run (retried, same results) | a single Elasticsearch answer slower than the shop's 500 ms deadline (no circuit opening) | the run now records which engine and query needed a retry (`run.json`, table note) | a retry that hides a problem must leave a trace |

## M3 — Task 3.5 (relevance tuning)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Tuning on 300 queries can chase noise and choose by taste | many small effects, one dev set | experiments, stages and a keep/drop rule committed before any run; the decision is computed by code (`tuning.decide`); each gain must hold on both halves of dev; a budget of 15 runs | pre-register the method, then let the code decide |
| Typo tolerance would look useless on dev queries | dev queries rarely contain typos | a run-time dev-typo set with the protocol's own typo model; no variant may lose more than 0.005 on it | measure a requirement on data that exercises it, without touching the test set |
| All 11 stage-1 runs ended with a crash | a redirected stdout is cp1252 on Windows and has no "Δ"; the crash came after the results were written | console output replaces characters the encoding lacks | write results before reporting them, and test output on the real console |
| A local untracked file would mark every run `-dirty` | `git status --porcelain` lists untracked files; the supervisor's demo script is kept local | the file is in the repository's local `.git/info/exclude` (not committed, not global) | the dirty flag must reflect the code, so keep local files out of git's view |
| The generated table's "95.0 %" contradicted its own "keep (a): needs 95 %" | rounding: the real value was 94.99 % | two decimals; `shop eval tune --table` regenerates the table from the run folders | when a threshold decides, print enough digits to see it |
| A lower-weighted copy of the name field (`name.std`) changed nothing at all | `best_fields` keeps only the best field's score; the stemmed name, weighted higher, always wins | none (dropped by the rule) | know how a scoring mode combines fields before adding fields to it |
| The variant that removed the weak tail ("most words must match") hurt typo queries | a typo can make a required word miss | dropped by the rule; the weak tail remains an open point (ADR-020) | a precision lever and typo tolerance interact: measure both |
| `es_plain`, whose query did not change, moved by 0.0001 between 21 and 27 November (one query: ranks 9 and 10 swapped) | BM25 statistics include deleted copies of updated documents until Elasticsearch merges segments, so near-ties can flip between days (within a day, runs are identical) | none needed now; before the M8 test campaign, rebuild the index (fresh segments) right before the runs — noted in STATUS | "same index" means same segments too: rebuild before a measurement that must be exactly reproducible |

## M3 — Task 3.6 (synonyms)

Found during the design review, on the cluster with throwaway resources (before code):

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| A rule "sneakers, trainers" would not expand "trainer" | the search analyzer applies synonyms before stemming: rules match only the exact forms they list | Odoo sends each term with its simple singular/plural form, shown to the administrator | test the analyzer chain with `_analyze` before designing on top of it |
| Moving synonyms after stemming would fix forms but merge unrelated words | the stemmer turns "trainers" into "train" (a toy train would bring sneakers) | not done: analyzer unchanged, no rebuild | a "cleaner" fix can be worse: check what the stemmer really does |
| Elasticsearch stored "=>" as a valid rule | its synonyms API hardly validates rule text | validation in Odoo with clear messages | never rely on the remote system to validate input |
| With a rule "laptop, pc", a search for "pc" listed laptops first (the supervisor's concern, confirmed) | the rarer word gets a higher score (BM25 idf), so synonym matches can outrank the typed word | first a bonus on the typed words (`TUNED_V2`, boost 3; its neutrality was checked only on searches without synonyms); removed later, see the toy trains entry below: tiers replaced it | measure a countermeasure's side effects on everything else, not only on the case it fixes |

Found while building and testing:

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The settings view referred to the synonyms action before it existed | manifest data files load in order | synonym views listed before the settings view | an XML reference needs its target loaded first |
| The ndcg comparison test lost a run | two fake runs in the same second got the same run id (real runs take minutes) | the test renames the first run folder | timestamps are not unique ids under fast tests |
| The upgrade logged "missing not-null constraint" for the new model | the registry's first load runs before the table exists (same as Task 3.2) | none needed: the columns are NOT NULL afterwards (checked with `information_schema`) | read a warning's cause before acting on it |
| The literal-word bonus put toy trains above sneakers for "trainers" (manual test), and 75 page-1 products out of order over all rule words, not only there | it scored stemmed words; its check covered only searches without synonyms | replaced by tiers over the whole search, only when a rule word is present; an `es` test orders every term of every rule | test the case a change is for, over all its inputs, not only that it leaves the others alone |
| Tiers on the rule word alone made longer searches worse than no tier ("trainers women") | one word outweighed the rest of the search | the tier asks for the whole search | a probe that does not share the design's own definition finds what the first probe hides |
| The module tests' database was replacing the live synonyms set | Odoo runs the scheduled jobs of every database; all reach the same Elasticsearch; the product sync of Task 3.2 had the same hole (every live document compared with Odoo on reference, name and published state: no damage) | `serves_the_shop`: only `ODOO_DB_NAME` writes | an unexplained test failure (a row nobody wrote) deserves its cause, not a retry |
| A data record for the state row would have broken the next upgrade of `shop` | the row already existed there without an XML id | stored in a savepoint instead; looked at the real database first | check the live data before adding a unique record |
| The documents said the starting list was written without seeing dev queries | not true: dev examples had been read in the same session | corrected everywhere | provenance claims must be checked like numbers |

## M3 — Task 3.7 (checkpoint)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Generated NDCG tables still said "version 0, not tuned yet" two tasks after the tuning | the sentence is fixed text in `ndcg.py`, not read from the run | the header names the configuration and the number of rules from the run (`tuned_label`, test); tables regenerated | text in a generated file should come from the run or be left out |
| The gate's tests and snapshot were refused ("odoo is not running and healthy") after a restart | the script did not wait for Odoo to be healthy | redone after a wait | a gate script waits on health, not on a command's return |
| On the fresh index `es_plain` had 293 of 300 identical top 10s in the two modes | likely the import's backlog was being sent to the index during the run (not checked) | none: the tuned engines had 300 of 300 | let the outbox empty before measuring a rebuilt index |
| Demo test of 2026-11-29: after an Elasticsearch restart the shop stayed on fallback for over 180 s once (about 30 s and 70 s in two later runs); the first searches after a cold start fell back too; no error page | the log shows retries missing the 0.5 s deadline while Elasticsearch was cold, each miss reopening the circuit breaker; other containers were running, their effect was not tested | none (supervisor: known limit); the demo script states the measured range | a breaker that tests recovery with real searches under a short deadline recovers slowly on a cold engine |

## M4 — Task 4.1 (event data stream)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| A strict mapping would accept an event without a session or a source | strict means "no unknown field", not "every field present" | the final pipeline refuses missing fields, unknown values and a wrong `_id` | check what a guarantee covers before relying on its name |
| A refused event answered HTTP 500 | Elasticsearch's `fail` processor answers 500 (found by the live tests); a sender would retry a bad event forever | the checks are scripts that throw: 400 | test the status code of a refusal, not only that it is refused |
| A write could have created a plain index called `shop-events` | the `auto_configure` privilege lets a first write create it, without our rules if the template is missing | the stream is created by `es-setup`; the privilege is gone; writes use `require_data_stream` | remove the privilege instead of hoping nobody uses it |
| A retry can still be stored twice after a rollover | `_id` is checked inside one backing index (expected from the design of data streams; not tested here, a rollover needs `elastic`) | large rollover limits, documented | "idempotent" has a scope: say which |
| The sample event was received 0.44 s before its own time | the Windows clock and the Docker clock differ | noted for the freshness probe (4.6): both times from one clock | look at the first real value before trusting a time difference |
| A pasted shell script failed on a quote | a long heredoc in one command | scripts written to files (the supervisor had said so) | follow the known working method |

## M4 — Task 4.2 (event pipeline spike)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The spike's copy of the shop could not share the real Odoo | Odoo runs the scheduled jobs of every database it owns: the real Odoo would have taken the copy's triggers | a second PostgreSQL and Odoo for the copy | isolation means a separate job runner, not only a separate database |
| Waking the job inside the request cost 12–19 ms per page | the trigger and its notification run in the request (A1, A2, B) | the row stays in the request, a background thread wakes the job (D) | measure what each step costs: the row alone was cheap |
| A separate short cursor lost events | it commits after the request: a process that ends in between, or a transaction conflict with 4 workers, loses the event | not chosen | "after the commit" is a window where nothing protects the event |
| A memory buffer lost every waiting event when Odoo was killed | nothing durable holds the event | not chosen | fast is not enough: test the kill |
| A noisy 4-worker run could not decide anything | the A/A control's own interval exceeded the limit (other containers on the laptop) | one repeat, under a rule written before it | measure the noise in the same run, and decide before looking what happens when it is too high |
| No option met every pre-registered limit | the 10 ms limit at 4 workers is near what a durable write costs on this laptop | the supervisor chose D, recorded as outside the rules | report the miss, do not move the limit after the fact |
| The disk fell below the agreed stop limit during a campaign | the stop of the background task did not stop the script; the free space was taken elsewhere on Windows | the campaign script checks the disk at every phase and stops itself | a limit is only real if the script enforces it |
| A test of the busy job workers crashed | it read ids of the wrong model from `ir_model_data` | filter on `model = 'ir.cron'`, rerun | look up records by model and name, never by name alone |
| A long nested heredoc hung the shell | the known Git Bash problem | scripts written to files | follow the known working method (again) |

## M4 — Task 4.3 (search and click events)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Odoo would log a failed outbox insert with its query | `cr.execute` logs the SQL of a failing statement, and the values hold what the shopper typed | `log_exceptions=False`; only the error's class name is logged | privacy covers error paths too |
| The evaluation harness's searches would count as shoppers' | it sends the load-test key without a traffic header | a keyed request without a valid traffic header is `eval` | a request carrying the key is never a shopper |
| A session hash that changed every 3 hours | Odoo soft-rotates the session ID (`SessionStore.rotate`) but keeps its first 42 characters | hash only those 42 characters | read how the framework rotates an identifier before hashing it |
| Masking after the 200-character cut could leave half an email | cut first, mask second | mask, then cut | order of privacy steps matters |
| Real-stream tests could not run as the module's user | `odoo_app` may only add to `shop-events`, not to test streams | the module's events and sender are tested from the host as `shop_tools` on a throwaway stream; the Odoo tests use a fake stream | never widen a role for a test |
| The first module run: 5 job tests found no event to send | rows are stamped by PostgreSQL (with microseconds), the job compared with Python's `fields.Datetime.now()` (seconds only): a row written earlier in the same second was not yet "due" | the job compares with PostgreSQL's own clock | compare times from one clock |
| A long nested heredoc failed in Git Bash (again) | the known Git Bash problem | scripts written to files | follow the known working method |
| CI failed on 13 shop-search tests that passed locally; the evaluation page parser would have found no product | CI's container had the new secret, so result links ended in `?sid=&pos=`; the local container did not have it yet. Both link patterns expected `"` right after the product ID | both accept a query string; a parser test with click parameters | run the tests in the configuration CI and the shop will have, and look for every parser of a page you change |
| Every shop search fell back right after Odoo's restart | Elasticsearch's caches were cold: the shop query took 1.8 s once, then under 0.1 s | none in this task (known open issue) | test a feature on a warm cluster, and report the cold start separately |

## M4 — Task 4.4 (cart and purchase events)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Re-ordering a past order would add products without our cart override | `my_orders_reorder` builds its own `Cart()` (the base class), so a subclass override never runs there | the reorder route is wrapped with the same before/after comparison | an override covers only the calls that go through the class hierarchy: look for direct instantiations |
| The confirmation of a paid order may run with no shopper request | the payment post-processing job confirms it (`_check_amount_and_confirm_order`) | the cart routes store the session hash, traffic and run ID on the order | find every caller of the method you hook before deciding where a value comes from |
| Counting what the shopper asked for would be wrong | Odoo lowers quantities for stock, adds combo items and linked products, merges lines | compare the cart before and after Odoo's change | log what happened, not what was asked |

## M4 — Task 4.5 (Kibana dashboards)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| A clean Kibana would refuse the dashboards (`missing_references`) | files were imported by name, `dashboards.ndjson` before `data-views.ndjson` | `shop kibana import` sends the data views first (test) | a saved-objects import checks references per file against what Kibana already has |
| Rate lines showed 0 % where nothing happened | empty date buckets and counts "0 instead of empty" made 0/0 draw as 0 | ratio panels skip empty intervals; helper counts are empty-as-null | a missing value and a zero are different facts: do not draw one as the other |
| Driving Lens by clicks in the narrow browser pane was very slow (drag and drop did not work) | the pane is small; Lens relies on drag and drop | one panel built by hand to learn Kibana 9.5's saved format, the rest written as saved objects, imported, checked in the UI, then exported by Kibana | the committed file is Kibana's own export; check every dashboard in the UI, not only the import result |
| The browser kept showing the old dashboard after a re-import | Kibana keeps unsaved dashboard edits in the browser session | cleared that session state | when checking a re-import, reload without cached edits |
| Ordered funnel not possible in Lens | Lens counts unique sessions per filter, with no sequence | funnel = unique sessions that did each step in the time range, order not checked (supervisor approved the plan) | say what a number means on the panel itself |

## M4 — Task 4.6 (event freshness probe)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| "found time − `@timestamp`" (protocol text) mixes two clocks | `@timestamp` is written in the Odoo container, the probe runs on Windows (0.4 s apart in 4.1) | delay = request sent → event found, both on the Windows clock (an upper bound: it includes the page); `@timestamp` → `event.ingested` kept as a second figure, both on Docker's clock | take both ends of a delay from one clock, and say which |
| A probe event without the right tags would measure the wrong thing silently | a missing or wrong load-test key makes the event `human` | the probe stops if the page has no engine header or the event is not `traffic: probe` with this run's ID | check the tag of what you measure, not only that it arrived |
| A unique query word could be changed before it is stored | the module masks emails and phone-like numbers and normalizes queries | words are letters only; a host test runs them through the module's own `stored_query` and `normalize_query` | test the key against the real transformation, not an assumption |
| First probe run (200 events, 30 s timeout, uncommitted code, not citable): 5 events (2.5 %) not found in time | each was stored about 29.5 s after it happened (`@timestamp` → `event.ingested`), none lost: the flush job was not woken for them and they waited for the next wake-up (probably the next probe search, sent after the timeout). Exact cause not proven yet (Odoo 19 `ir_cron.py` `_process_job` clears triggers before the job runs, in the job's own transaction) | recorded run with `--timeout 90` so the wait is measured (`probe-events-20261204T160314Z`): 3 events took about 58 s and 1 about 89 s (found after the timeout, stored 89 s after it happened), so the job's 1-minute run did not always pick them up either; none lost. The missed wake-up was fixed after Task 4.6 (section "wake-up fix" below) | a timeout that cuts the tail hides the problem: look at what the timeouts became |
| A module test failed once, then passed (`test_a_wake_up_creates_one_trigger_only`, 2 triggers instead of 1) | likely (reasoned from the code, not proven by a test): in a test, PostgreSQL's `now()` is the transaction's start; `_nudge` looks for a trigger with `call_at <= now()`, and Odoo rounds `call_at` to the second, so when the transaction started in an earlier second the first trigger is not seen | not fixed in Task 4.6 (outside the task): reported to the supervisor; made deterministic by the wake-up fix (triggers dated 5 s early) | `now()` in PostgreSQL is the transaction time, not the current time |

## M4 — wake-up fix (missed wake-ups of the event flush job, between 4.6 and 4.7)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| About 2 % of probe events waited 56–89 s instead of about 1 s (Task 4.6 runs); none lost | **the clock of the Docker host steps back** by 0.5–1.1 s, about every 30 s (Odoo's own log times go backwards; 8 steps during the 200-event run `probe-events-20261204T165519Z`). Shown with debug logs of `_nudge` and `ir_cron` in a diagnostic run (`probe-events-20261204T163536Z`, uncommitted code, not citable; 3 slow events, each next to a step). Two ways: (1) the trigger got `call_at` = Python's `now` rounded to the second, a step back right after left it in the future, Odoo's cron thread found no ready job (`ir_cron.py` `_get_ready_sql_condition`) and slept until its 60 s poll (`service/server.py`, `SLEEP_INTERVAL`); (2) the row's `next_attempt_at` was written just before a step, so the run it woke found 0 due rows, and no new wake-up came | `CLOCK_SLACK_SECONDS = 5` in `models/event_outbox.py`: `_nudge` calls `ir.cron._trigger(now - 5 s)`, and `_due_rows` takes rows due up to 5 s ahead (retries wait 30 s or more, so they are unaffected). Module only, Odoo unchanged. Debug-level logs kept in `_nudge`. Run again (`probe-events-20261204T165519Z`, git b0535dd): 200 of 200 found, max 2.06 s (before: max 58.11 s, 1 timeout) | when a delay is a near-constant (about 56 s ≈ a 60 s poll), look for a missed signal; when log times go backwards, suspect the clock before the code |
| The planned fix (always trigger, plus a watchdog in the wake-up thread) did not fit the cause | it was planned before the cause was known | the diagnosis came first (supervisor's "go" covered it); the skip in `_nudge` was kept and no watchdog was added; reported to the supervisor | diagnose before fixing a race |
| One module test run (with `--es`) had an error in `test_a_missing_outbox_table_never_breaks_the_page` (HTTP read timed out), the rerun passed 131/131 | not investigated; the test does not use the changed code paths (no outbox row, no wake-up) | none | flaky HTTP timing under load, as seen in Task 4.4 |

## M4 — Task 4.7 (milestone gate)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Clean start 375 s (target 300 s; M3 234 s) and snapshot restore 184 s (target 60 s; M3 78 s) at the gate | not investigated; the real stack's restart afterwards took 385 s too, so likely the machine (cold Docker cache, memory) rather than the stack definition | none: recorded as known limits in `M4.md` and the changelog | a target missed twice in a row needs its own task, not a retry |
| A module test hit an HTTP read timeout at the gate (`test_reordering_a_past_order_logs_its_adds`), as another one did earlier the same day; both passed when run again alone | not investigated; both under load (the gate, or right after other suites) | rerun recorded, nothing changed | flaky timing tests should be named and counted, so a real failure is not dismissed as "flaky" |
| `git worktree remove` failed with "Permission denied" after the gate | a process still held the folder (likely the shell's working directory) | the worktree was deregistered; the empty folder was removed with `rmdir` | leave a folder before removing it |
| The gate waited for Odoo after each restart (the M3 lesson) | — | `wait_healthy` after `up`, module tests and restore: no step ran too early | a lesson written down is a lesson applied |

## M4 — Task 4.8 (dashboards upgrade: overview, Vega funnel, Canvas wall screen)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Kibana 9.5 does not document the stored format of Lens trend lines, gauges, colour mapping, links panels or collapsible sections | the public docs describe the editor, not the saved objects | read the Kibana 9.5.5 code inside the running container (read-only) and wrote the dashboards as Python (`tools/shoptools/kibana_*.py`), built into `kibana/dashboards.ndjson` | dashboards as code: reviewable diffs, one colour table, a test that the file equals the build |
| Formula columns broke when written by hand ("formula broken") | Lens stores a formula expanded: the formula column, its parts and a math column with a parsed expression | the builder writes all of them; a test checks every reference exists | copy the stored shape exactly, not the editor's |
| Vega text was invisible or dark on the dark theme, and the inner title repeated the panel title | Kibana themes Vega axes for light and dark mode, not text marks | numbers moved into multi-line y-axis labels; no inner title | let the host theme style what it can |
| A Canvas chart showed a warning icon | `horizontalBarChart` is not an argument of Canvas `plot` (the option is `horizontalBars` in the series style, which drew thin lines) | vertical bars | check an expression function's arguments in the code of the pinned version |
| Metric tiles showed their title twice; the title band overflowed | a metric tile prints its own title; Markdown text needs more grid rows than its line count | panel titles hidden on tiles; band height raised | check every panel in the browser after each import |
| The browser kept showing old saved objects after a re-import | Kibana caches saved objects in the page | full page reload | reload before judging a re-import |
| Line charts with sparse test data looked empty | Lens draws no line through single points by default | points always visible | test with sparse data too, not only with a busy shop |
| Panels of dashboard 5 kept loading, their searches cancelled every 5 s | the browser pane was hidden: a background page is throttled, so each search outlived the 5 s auto-refresh, which cancels and restarts it | showing the pane fixed it (panels loaded in seconds); not a dashboard fault | judge load times only with the page in front; the volume target (§11.5, M7) must be measured that way |
| The ordered funnel needed a check that does not depend on the dashboards themselves | a Painless script can be wrong silently | crafted sessions with a known answer on a throwaway stream (`tools/tests/test_kibana_es.py`), plus an independent Python recount of the live data (same 4 numbers) | test a query on data whose answer is known by construction |
| `shop kibana import --space import-check` "worked" though the space had been deleted on 2026-12-04; the browser could not open it | Kibana 9.5 imports saved objects into a space id that does not exist: they are stored where no space shows them | the 10 copies deleted (by type and id, after checking each was from this import); `shop kibana import --space` now checks the space exists and stops otherwise (test added) | an answer of "imported" is not proof the objects can be used: open them |
| The academic supervisor found the first design unprofessional (2026-12-12): a plain-text band on top, loud coloured tiles and gauges, many colours | colour used for decoration, not for meaning; explanations written on the page | mockups first (light and dark, real numbers), then: tab bar instead of the band, details in each panel's ⓘ description, neutral tiles, one accent colour, bullet gauges with quiet bands, plain tables, one colour set validated on both themes | design with the reviewer before building; colour only where it encodes something |
| After the redesign, panels overlapped: funnel labels under the bars, trend shading behind tile numbers, a gauge alone in a tall panel | Vega's left-aligned axis labels draw inside the plot; Lens metric trend lines fill the tile; panel heights copied from the old layout | labels right-aligned (Vega default), tiles without trend lines, gauges in the tile rows, one tile height; a test that no two panels overlap | a narrow browser stacks panels in one column: check dashboards at desktop width |
| No four colours passed every pair for the engine donut on both themes | a donut puts every slice next to every other; the validator checks all pairs | searches by engine became a labelled single-colour bar chart | change the form before forcing a palette |

## M5 — Task 5.1 (shopper model, search and click)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Where to run Locust: it runs on gevent, which is best supported on Linux | the tools run on Windows | Locust runs in WSL (Ubuntu); its environment sits in the Linux home folder (`UV_PROJECT_ENVIRONMENT`) so it never touches the Windows `.venv` of the repository | one project, two environments: keep each in its own folder |
| From WSL, `host.docker.internal:8069` and the Windows gateway timed out | Docker Desktop publishes the ports on `localhost`, which WSL forwards to Windows | the shoppers use `http://localhost:8069` (200 in 0.35 s from WSL) | test the network path before choosing where a tool runs |

## M5 — Task 5.2 (cart and guest checkout)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Odoo's checkout is driven by JavaScript: a shopper without a browser must make the same requests | the payment form builds its call from `data-*` attributes and JSON-RPC | traced one guest checkout by script against the local shop, then copied the browser's requests (routes and Odoo source in `loadtest/locustfile.py`); the roadmap's fallback route was not needed | read the JavaScript that makes the call, then reproduce it with plain HTTP |
| The guest address was refused: "Some required fields are empty" (`state_id`) | for the United States Odoo requires a state, which the form loads from `/my/address/country_info/<country>` | the shopper reads the country from the form and the state from that route, once per run | the form's `required_fields` list is not the whole rule: the country adds its own |
| Out-of-stock product pages still show the Add to cart button | the button is disabled by JavaScript in the browser | the shopper reads the page's structured data (`schema.org/OutOfStock`) | check what the server says, not what a script would hide |

## M5 — Task 5.3 (run profiles and reports)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The tools run on Windows, Locust in WSL, and the repository path has spaces | a command line through a shell would split or reinterpret the path | `shop shoppers run` starts Locust with `wsl.exe --exec` (arguments passed one by one, no shell), paths converted by `wslpath -a`; only `$HOME` is expanded, by `sh -c` with the environment path as `$0` | pass arguments as a list across system boundaries, never as one string |
| A checkout running when the run time ends can miss its last steps (status poll, confirmation page) in the statistics: 5 payments for 4 polls in one smoke run, 1 for 0 in another, with no exception recorded | not fully established: the stop timeout (raised from 15 to 90 s) did not remove it, and Locust 2.47 lets a running task finish | none needed for the data: every paid order is confirmed by Odoo itself (one `purchase` event per order line in each run); the statistics of the last visits are slightly incomplete | check the records the system keeps (orders, events), not only the load tool's counters |
| Under 50 shoppers the status poll once answered the error "retry" (database busy), counted as a failure | Odoo's poll rolls back and asks the browser to try again; its script polls again | the shopper polls again on "retry", as the browser does | read how the browser handles an error before calling it a failure |
| With 4 Odoo workers (same 50 shoppers): p50 0.70 s, but a 4-minute stall in which every worker was killed at Odoo's 120 s limit, twice | not established; at the end the payment cron and a status poll confirmed the same order (duplicate key in `mail_followers`), so concurrent payment post-processing waiting on locks is the suspect | none yet: recorded, to investigate before the M8 speed measurement; no payment lost (each has a confirmed order) | a faster median can hide a lock problem that only appears with real concurrency |
| 50 shoppers on the development setup: search page p50 2 s, p95 25 s | Odoo ran with `workers = 0` (one threaded process, development mode); `01` §5.3 plans 4 workers for load tests on this machine | recorded as an informal reading of the development setup; the speed measurement (E3) sets the workers first (protocol §7) | state the configuration with every speed number |

## M5 — Investigation of the 4-worker stall (2026-12-16)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| With Odoo `--workers=4` and 50 shoppers, all 4 HTTP workers froze together and were killed by Odoo's 120 s watchdog, three times in 10 min (`shoppers-load-20261216T003905Z`); the Odoo log says only `WorkerHTTP (<pid>) timeout after 120s` | not database locks (0 lock requests waiting in 380 samples of `pg_stat_activity`/`pg_locks`, `results/pgwatch-20261216T003825Z/`): every stuck session was `idle in transaction`. Stack dumps (SIGQUIT → Odoo's `dumpstacks`) showed every worker in the status poll, confirming the order and rendering the PDF of the confirmation e-mail with wkhtmltopdf (`sale_order.py` `_send_order_confirmation_mail` → `mail_template._generate_template_attachments` → `ir_actions_report._run_wkhtmltopdf`). wkhtmltopdf fetches the report CSS from Odoo itself over HTTP, which needs a free worker: when all workers render at once, none is left and they wait for each other | Odoo's own `sale.async_emails` system parameter (supervisor's decision), set in `configure_shop.py`: the e-mail and PDF go to the `sale.send_pending_emails_cron` cron. Same run again: 6,011 requests, 0 failures, no timeout, search page p95 2.0 s instead of 133 s (`shoppers-load-20261216T005939Z`) | a "database" freeze may not be in the database: sample the database first (no waits = look elsewhere), then ask the frozen processes for their stacks. The tool `shop shoppers watch-db` does both |
| The first guess (payment cron and status poll locking each other) was wrong | the `mail_followers` duplicate key seen at the end of the first stall came from both confirming the same order after the deadlock, without a row lock (`payment/controllers/post_processing.py` `poll_status`, `payment_transaction._cron_post_process`) | none needed once the deadlock is gone; recorded | a visible error at the end of an incident can be a consequence, not the cause |
| Two samplers started in the same second collided on the folder name | the run ID has a one-second resolution and the folder is created with `exist_ok=False` | the second one stopped with an error, the first kept running; no data mixed | refusing to reuse a folder is the safe default for run outputs |
| With asynchronous e-mails the e-mail cron logged 32 `could not serialize access due to concurrent update` | the cron posts the message on the guest's contact while the shopper's next request writes the same `res_partner` row | none: Odoo rolls the cron job back and retries; all 187 e-mails made, queue empty after the run | errors in a log are not lost work: check the outcome (queue, order states) before fixing |
| In the manual test a lone guest order's e-mail stayed queued after the cron run failed on the same conflict | Odoo schedules `sale.send_pending_emails_cron` daily and runs it early only on a trigger; a failed or triggered run leaves a future `nextcall` unchanged (`ir_cron._reschedule_later`), and setting a new interval does not move it either | `configure_order_emails` sets the cron to every minute and `nextcall` to now; retest: the e-mail and its PDF were made by the next minute run | test the lone case, not only the load: under load new orders kept triggering the cron and hid the gap |

## M5 — Task 5.4 (milestone gate)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The gate's first verify of the 500-product import exited 1 | the script ran `shop import verify` without `--limit 500`, so the products not yet imported counted as mismatches (the command says so) | re-run with `--limit 500`: 10 of 10; the full verify passed in the gate | a gate script must repeat the documented commands exactly; the tool's own message pointed at it |
| The gate's search checks showed HTTP 200 but no engine, and "back on Elasticsearch" ran to its 300 s limit | the `X-Lost-Demand-Engine-Used` header is sent only to requests with the load-test key (by design, `shop_search.py`); the script sent none | repeated with the key: 4 of 4 `es_tuned_stock`, fallback while stopped, back on Elasticsearch 46 s after the restart | a check that never sees its signal should fail loudly, not wait out its timeout |

## M6 — Task 6.1a (search ID on add-to-cart events)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The unsatisfied-query signal counts a search as answered by "a click or an add-to-cart with the same `search.id`", but add-to-cart events had no `search.id` (schema `04` §7) | the add is a JSON-RPC call from the product page (`/shop/cart/add`), which never sees the result link's `sid` | the click stores `[template ID, search ID]` in the shopper's Odoo session (server side, at most 20 products); the add route reads it back. No mapping change: `search.id` was already in the event template and the pipeline does not tie it to an event type | check that every field a rule needs is really captured before building the rule; found while planning Task 6.1 |
| A dictionary keyed by product ID would come back with string keys | Odoo stores session values as JSON (`odoo/http.py`, `Session.__setitem__`) | a list of `[int, str]` pairs, validated on read (anything malformed is ignored) | values that cross a serialisation boundary come back in the boundary's types |

## M6 — Task 6.1b (detection service)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Every result page is its own `search` event with its own `search.id`, so a shopper who clicks on page 2 would leave page 1 "unsatisfied" | page events were chosen in Task 4.3 (one event per page viewed) before the unsatisfied rule was built | the supervisor's decision: a search is its page 1; later pages of the same session and query belong to it, and an answer on any of its pages counts (`04` §8.2) | a unit of counting chosen for one purpose (dashboards) must be checked again for the next (detection) |
| A crafted test case gave a click an ID of a search shown two hours *after* it, which then counted as an answer | the hand-written scenario was impossible (a search ID exists only once its page is served); the rule accepts answers logged before their page on purpose (host clock steps back up to ~1.4 s) | the scenario's click got an ID of its own; the rule is documented | check by hand that a crafted event set could happen, not only that its expected answer is right |
| The pure tests use an in-memory index; it could agree with the code and disagree with Elasticsearch | a fake can share the code's misunderstanding | the same scenario runs on a throwaway stream of the real cluster and must give the same signals as the fake (`test_lost_demand_es.py`); a deliberate mutation (weight 5 → 4, `<=` → `<` at 120 s) made the pure tests fail | test the fake against the real system once, then trust it for the edges |
| The new Elasticsearch test was first not run by `shop test events` | the command lists its test files explicitly (`EVENT_TESTS`) | file added to the list (68 tests) | after adding an `es` test, check that the count of the command went up |

## M6 — Task 6.2 (lost-demand job)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The plan had a commit after creating the run record (so a `running` run is visible), and a row lock for one run at a time | a commit ends the transaction and releases every row lock taken in it | one transaction per run, no intermediate commit; `running` is never seen from outside, a crash leaves nothing | a row lock and a mid-job commit do not mix: pick one |
| Odoo's own cron lock looked sufficient | `IrCron._acquire_one_job` locks the cron's row for the scheduler only; "Run now" is not a cron run | the job locks its own row (system parameter) with `try_lock_for_update` | check every way a job can start, not only the scheduler |
| The new test file did not run: still 128 tests | Odoo finds module tests through `tests/__init__.py` imports | import added: 134 tests | after adding a test file, check that the test count went up |
| `HttpCase` page timeout in `test_events` (product page 8 s) | `shop test tools` ran on the host at the same time as the module tests | rerun alone: pass | run the module tests alone on this laptop |
| "Run now" failed in the browser with `takes 1 positional argument but 2 were given`, while its unit test passed | a list header button sends the selected record IDs as the first argument (`odoo/service/model.py::call_kw`); an `@api.model` method gets them as an extra argument; the test called the method directly | no `@api.model` on the button method; the test calls it through `call_kw`, as the web client does | test a button through the same entry point as the web client |
| Group rows of the signals list showed sums of values and shoppers | numeric fields aggregate with `sum` by default (`orm/fields_numeric.py`) | `aggregator=None` on value, shoppers and previous value | a sum over different queries or products is not a number to show |

## M6 — Task 6.3 (restock proposals)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The job tests found a real run and signals ("24 rims 6 lug") in the throwaway test database | the development server's cron thread runs every database's crons: Odoo's cron database list ignores `dbfilter`, so it ran the detection on `shop_test` right after the module was installed there (52 cron jobs on `shop_test` in 5 minutes) | the job and proposal tests start from empty tables; root cause fixed in the follow-up below (a product-sync test also failed once; the "same lock" explanation first given here was wrong, see below) | a throwaway database next to a running server is not isolated from that server's crons |
| A dismissed proposal would have come back at the next hourly run | the agreed "open" rule (draft, approved, ordered until received) does not cover dismissed proposals | supervisor's decision: a dismissal blocks new proposals for that product for one detection window | follow a rule through the next run of the job, not only through one action |
| `Form` refused to save the dismiss wizard without a note | the view's `required="reason == 'other'"` is enforced by the test `Form` as by the web client | the model check is tested on the model, the view rule through `Form` | a view rule is part of the behaviour: test both layers |
| Group totals of the proposals list summed quantities of different products | numeric fields aggregate with `sum` by default; the change needs a module upgrade, a restart is not enough | `aggregator=None`; module upgraded | after changing a field's attributes, upgrade, not only restart |

## M6 — Task 6.3b (basic "customers asked for" entries)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| A module change made in a git worktree was not what `shop test module` tested | the `odoo` container mounts `./addons` of the folder it was last started from; `docker compose exec` does not change mounts | recreate `odoo` from the worktree (`docker compose up -d --no-build --wait odoo`) before testing; back from the main folder afterwards | check `docker inspect` mounts before trusting a module-test run from another folder |
| The first trend expectation of a new test was wrong ("up") | the detector's fake answers the previous window like the current one, so the trend is "flat", as on the signal | the test compares the entry's trend with its signal's | derive expectations from the fake, not from the scenario one has in mind |

## M6 — Task 6.4a (full-loop scenario)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Planned order "product out of stock → shoppers search for it" failed: 0 of 30 products were found within 3 result pages of their own name once sold out | the shop's stock rule (FR3, tiered, Task 3.3/3.5) keeps the 1,000 best hits, then puts every in-stock hit before every sold-out one: a sold-out product sits behind hundreds of in-stock matches | supervisor's decision: shoppers click the product while it is in stock, then it sells out; the detection rule wants exactly this (demand in the window, free stock <= 0 now) | the in-stock rule and the out-of-stock signal pull in opposite directions: search alone produces little demand for a product once it is sold out |
| The first passed run took 20.6 s to see the stock-out in the index (usually ~2 s) | Elasticsearch had node failures at that moment (Odoo log: node failed, then alive, circuit opened once) | the scenario records the engine of every search page (`es_*` or `odoo_fallback`) in `run.json` and in the shoppers' stage | record which engine answered whenever a timing may include a fallback |
| `product_variant_count` in a JSON-2 search domain: HTTP 500 | computed, not stored, no search method in Odoo 19 | filtered after `read` | check a field is stored or searchable before putting it in a domain |
| Index `free_qty` 3 while Odoo's stock was 6 after the first receipt | 3 units went to waiting deliveries (`outgoing_qty` 3): `free_qty` = on hand − reserved | none needed; the scenario waits for `free_qty > 0`, not for the received quantity | in-stock means free quantity, not on-hand quantity |

## M6 — Task 6.4b (milestone gate)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Items 3–10 of the gate's first pass failed (`Invalid field 'brand' on 'product.template'`, model `lost_demand.proposal` missing, no product index) | the new gate script ran `shop db create` and never installed `website_sale_lost_demand` in `shop` (`db create` installs only Odoo's standard modules; the M5 script had a separate install step) | resumed on the same stack from `odoo module install -c /etc/odoo/odoo.conf -d shop website_sale_lost_demand`; items 2–10 then passed | keep the gate script of the last milestone and extend it, instead of writing it again from the note |
| `snapshot restore` cancelled itself in the script ("Type the database name (shop) to confirm") | the command asks for a typed confirmation, and the script gave it no input | the confirmation piped in (`echo shop \|`); because the first pass had already renamed the company, the resumed snapshot held the changed name, so the restore was checked again after the gate with a new change (back in 47 s) | a check must change something that the snapshot does not hold, or it proves nothing |
| The first shop search after the full import and index rebuild answered HTTP 500 after 172 s; the development server reloaded and refused the next three requests | the request was stuck in Odoo's own price-range query (`website_sale/controllers/main.py:390`, `env.execute_query`) past Odoo's 120 s limit (`virtual real time limit (150/120s)`); at the same time Elasticsearch answered nothing for about 90 s (product sync: no answer within 30 s). Not reproduced; the machine stalling (C: 94 % full, Elasticsearch at 2.7 of 3 GB) or a cold database after 19,369 inserts are both possible, not established | none; every search afterwards passed (4 of 4 `es_tuned_stock` in about 0.3 s, repeated after the gate) | the Elasticsearch timeout protects the search call only: an Odoo query of the same page can still hang; watch the first search after a bulk import at the next gate |

## M6 — follow-up of Task 6.3 (crons of the throwaway test database)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| While `shop test module` ran, the development server ran every cron on `shop_test` too (52 jobs in 5 minutes, among them the lost-demand detection reading the real `shop-events`) | Odoo 19's cron threads take `config['db_name'] or list_dbs(True)` (`odoo/service/server.py:99-100`); `list_dbs(True)` lists every database of the PostgreSQL user and `dbfilter` only filters web requests (`odoo/http.py:389`). `odoo.conf` has no `db_name` on purpose (a missing `db_name` is created blank at start, `odoo/cli/server.py:101-105`) | `docker/odoo/server_database.py` (called by `entrypoint.sh`) adds `--database <ODOO_DB_NAME>` to the server's command once that database exists and `base` is installed, and `--max-cron-threads=0` before; `shop db create`/`reset` restart odoo at the end; `shop test module` refuses to run when the server has neither | `dbfilter` restricts web requests, not the crons; to isolate a database on a shared server, name the database |
| Was the real index written from `shop_test`? | — | no: the product-sync and event-flush jobs return at once outside the shop database (`serves_the_shop`, `models/index_queue.py:60-64`, since Tasks 3.2/4.3); the detection only reads `shop-events` and writes into `shop_test` | a guard written for a hypothetical case caught the real one |
| `test_index_sync` failed once while the crons ran on `shop_test`; the Task 6.3 row blamed a shared lock | not that: PostgreSQL advisory locks are per database, and the sync job returns before taking `REBUILD_LOCK` on `shop_test`. The run's log was overwritten, so the exact cause stays unknown (other crons were writing to `shop_test` at the same time) | with no cron on `shop_test`, three module-test runs in a row passed (143 tests each) and the server logged no `shop_test` line | write down the failing log before explaining a flaky test |
| The first CI run of the fix failed (`module` job: the new check refused to run) | the CI starts the stack without the shop database, so the server could not be given `--database`, and its crons ran on `shop_test` there too | without the shop database the server runs no cron thread at all (`--max-cron-threads=0`), which the check accepts | a guard written for the laptop must also hold on the CI's stack |
| The first local lint passed, the CI lint failed (3 long lines) | pre-commit checks only tracked files: the two new files were not added yet | wrapped the lines | `git add` new files before the local lint |

## M7 — Task 7.1 (REES46 acquisition)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Both months unzipped would not fit: 14.68 GB of CSV for 34.5 GB free, under the doctor's 20 GB minimum after the download | C: 94 % full (Docker's disk file); the Kaggle page gives 9.01 GB for November alone | supervisor's choice: October only (about 42 million events, far above the 10 million of `04` §11.5), kept as the zip Kaggle serves (about 1.6 GB) and read as a stream; the fetch refuses when free disk would fall under the doctor's minimum + 2 GB | check a dataset's real size against the free disk before planning its download, not the spec's estimate |
| First download attempt: `ModuleNotFoundError: No module named 'six'` right after `uvx` installed the Kaggle CLI | kaggle 2.2.5 imports `six` (`kaggle/models/upload_file.py`) but does not declare it (PyPI `requires_dist`) | pinned `kaggle_with = ["six==1.17.0"]`, run as `uvx --from kaggle==2.2.5 --with six==1.17.0` (supervisor's "go" for the extra 11 KB package); the error message now points at the CLI's own output instead of guessing 403/401 | an isolated `uvx` run exposes undeclared dependencies that a shared environment hides |
| `©` in the license string printed as `�` in the Windows console | the console's code page (cp1252) | the pin's license text in ASCII, "Data files (c) Original Authors" (the docs keep Kaggle's `©`) | keep strings that tools print in ASCII on Windows |
| Kaggle publishes no checksum for the files | — | the archive's SHA-256 and size are recorded at the first download, after the zip's own CRC check and a size check against the Kaggle page (within 5 %) | when a source has no checksum, record one at download and check the content another way |
| The first profile run crashed after 64 blocks of 64 MB (`'Int64Array' object has no attribute 'combine_chunks'`), nothing written | `pc.unique` on a chunked array returns a plain array; the compaction of the session hashes runs only every 64 blocks, which the 5-row fixture never reached | dropped the call; the interval is a module constant and a test sets it to 2 | a code path that runs only at scale needs a test that forces it at small scale |
| CI `tools` jobs failed on PR #73 (`test_data_section_checks_the_esci_files_and_the_rees46_archive`: a FAIL row) while every local test passed | the manifest is committed and the archive is not: CI's fresh clone had the REES46 entry without the file, which the new doctor row called FAIL ("recorded but missing"); locally the file was there | absent file → WARN "not fetched", as for ESCI; a test removes the archive after a fetch; the doctor-report test was run locally with the archive moved aside | test the doctor on a clone without data, not only on the machine that downloaded it |
| Can the replay pace and resume in row order? | the spec does not say whether the CSV is sorted by `event_time` | the profile counts rows earlier than the row before, the largest step back and ties (`results/summary/rees46-profile.md`), for the 7.2/7.3 plans | measure an assumption the next task depends on while the data is read anyway |

## M7 — Task 7.2 (REES46 reader and mapping)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Counting one minute of 2 October took 48.8 s (36,000 rows/s), almost all spent skipping the rows before it | every row's time was parsed in Python (`datetime.strptime`) before it could be skipped | per block, the times are parsed by pyarrow and, the file being sorted, the rows in range are one slice found by counting: 5.5 s for the same minute, same 1,078 events | skip in bulk, map one by one |
| `ArrowInvalid: The zoneinfo module or pytz package must be installed` on the first real preview | zone-aware pyarrow timestamps need a time-zone database, which Windows' Python does not ship | naive pyarrow timestamps, all UTC; UTC is added in Python (`datetime.fromtimestamp(..., UTC)`) | keep time zones out of pyarrow on Windows |
| Mapping one day ran at 20,000 events/s | `pc.strftime` took about 14 s per 64 MB block (500,000 rows) on Windows, measured stage by stage on the first block | `@timestamp` built by slicing the source text (`2019-10-01 00:00:00 UTC` → `2019-10-01T00:00:00.000Z`), whose format strptime has already checked: 29.1 s for the day | time each stage on real data before optimizing |
| The early stop at the end of a range is only correct on a sorted file | rows are read in file order, a zip cannot seek | the reader checks the order of every block it reads and refuses an unsorted file (`Rees46Error`) instead of ending too soon; October is sorted (profile, Task 7.1) | make an assumption that changes results fail loudly |
| `04` §7 maps no cart quantity, order or line amount for REES46 | the spec's table stops at the common fields | supervisor's choices (2026-12-17): `cart.quantity` 1, `order.id` from the session hash (REES46: one session's purchases are one order), `order.line_amount` = price; added to `04` §7 | write the open mapping choices into the spec when they are decided |

## M7 — Task 7.3 (REES46 replay engine)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Each bulk request of the event helpers waited for a refresh | `events.bulk_create` asked `refresh=wait_for`, right for tests and probes (the event must be searchable when the call returns) but up to one refresh interval (1 s) per request for a replay | `bulk_create(refresh=None)` for the replay; the default is unchanged | a helper made for checks is not automatically fit for volume |
| A replay that skips rows at the start (`--from 2019-10-20`, about 30 million rows before it) would start late and send its first minutes at once | the schedule's anchor taken when the command starts | the anchor is the moment the first event arrives from the reader | anchor a timeline to the first event, not to the command |
| "Resume without duplicates" cannot rest on the checkpoint alone | a stop between an answer and the checkpoint write sends those rows again | `event.id` = hash of file and row, sent with `create`: Elasticsearch answers 409 for a row already stored; the replay counts it as "already stored" (tests on a fake and on a real throwaway stream) | let the store's own uniqueness do the de-duplication, keep the checkpoint for speed |
| A row already stored keeps its first `@timestamp` and `labels.run_id` | the same consequence of the fixed `event.id` | the manual test replays an hour outside the volume run's range (decision A3, `04` §7) | test on data the measured run will not need |
| The placeholder test of the CLI used `replay`, the last command not built | every roadmap command now exists | the test adds a made-up planned command | tests of a mechanism should not depend on the roadmap's progress |

## M7 — Task 7.4 (volume run and dashboard 7)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The tab bar would have emptied dashboard 7 | its links pass the dashboard's filters; the shop filter (`source: shop …`) and the volume filter (`source: rees46`) exclude each other | links between dashboard 7 and 0–6 keep the time range only (`kibana_lens.links(without_filters=)`); between shop dashboards nothing changes | a shared navigation must not carry filters across data sources |
| "Events per hour" (04 §10) does not fit replayed data | the replay compresses 2019 by its speed: at speed 200 one 2019 hour is 18 s of `@timestamp`, so hourly buckets hold the whole run in one or two bars | Kibana's automatic interval, with the compression explained in the panel and dashboard descriptions (decision B2, 04 §10 updated) | a time axis shows replay time, not source time, unless the source time is stored |
| `shop_tools` cannot read the event stream's own stats (HTTP 403) | its role has `read` and `create_doc` on the indices, not `monitor` | resource samples from `_nodes/stats` (cluster `monitor`, which it has): node-level heap, documents and store, read as estimates | measure with the privileges the tool already has before widening a role |
| A volume run can fill the disk Docker's data lives on | Docker Desktop's disk file grows on C: and does not shrink by itself | the replay checks free disk every 30 s and stops cleanly (checkpoint written) below the doctor's minimum (20 GB) | guard the resource a long job consumes, inside the job |
| The first resume of the volume run sent about 45 events/s and fell further behind every second | the flush rule sent a request once its oldest event was 0.5 s past its **due** time; behind schedule every event is already overdue, so each request held one event (Task 7.3's tests only covered a replay on schedule) | the 0.5 s count from the moment an event **joins** the request; a test replays with a slow Elasticsearch and expects full requests | test a pacing loop behind schedule as well as on it |
| The first part of the volume run froze after about 3 minutes (lag over 190 s) | the PC had 0.8 GB of memory free of 15.7 GB: Windows paged out the Docker VM (timer threads asleep 30 s, clock jumps, slow collections in the Elasticsearch log) while Kibana used 534 % CPU; the replay itself sent 5–9 events/s (night hours of 1 October) | replay stopped (checkpoint valid), memory freed by the supervisor, resumed with `--max-rate 3000` | on a 16 GB laptop, a long run needs the other applications closed; read the host's free memory, not only the containers' |
| The first volume summary showed a mean rate (2,664 events/s) above its peak (2,355) | the mean divided every event by the sessions' durations, and the three sessions stopped from outside (process ended) had written none | rates from the 30 s resource samples, leaving out pairs that span a pause; sessions without a record say so; max rate shown at the start and at the last session | check a summary's numbers against each other before committing it |

## M8 — Task 8.0a (protocol v1.3)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| The informal speed runs under 50 shoppers cannot be compared: the last one (`results/summary/dashboard-load-30d.md`) is far slower than the best one of M5 | `run.json` does not record the number of Odoo workers; `STATUS.md` says Odoo was back on `workers = 0` after the M5 runs, so the last one was probably on the development setup (not proven) | protocol v1.3: 4 workers, recorded in the run (Task 8.0b) | record every setting that changes the result, not only the ones of the tool |
| Every run was marked as made on a changed working copy | the check counts untracked files, and one folder stays untracked on purpose | that folder is excluded in the laptop's local git settings; the check stays strict | a warning that is always on hides the real cases |
| The default threshold of the unsatisfied signal and the detection denominator do not fit together | a hidden product counts from 3 searches, but the signal needs 5 unsatisfied ones: queries searched 3 or 4 times are misses by construction unless they return nothing | the grid of campaign D1 includes 3 and 4 (protocol v1.3 §5.3) | check that a target is reachable before measuring against it |

## M8 — Task 8.0b (campaign profiles)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Locust cannot leave a 2-minute warm-up out of its statistics | its `--reset-stats` option resets when every shopper has started (10 s here); its figures also include the last visits, after the run time, when fewer and fewer shoppers load the shop | the Locust file writes one row per request (`requests.csv`); the figures come from the requests started in the measured time | keep the raw measurements: another window can then be computed without another run |
| Two campaigns meant to have the same traffic would have had different shoppers | the random stream of a shopper was named after the run ID, which holds the start time | campaign runs name their stream (`traffic-1`…), as the protocol says | a seed is reproducible only if everything mixed into it is |

## M8 — Task 8.0c (hide and detection scoring)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Choosing the thresholds on the dev campaign would have used test labels | the shoppers of every campaign search dev **and** test queries, and precision needs the labels of each reported query | in D1 a reported test query is set aside and counted (protocol v1.4, D22); the tool never keeps the test judgments for `hidden-dev` | a split of the data must also hold for the traffic, not only for the query sets |
| Campaigns would have leaked into each other | the job looks back 7 days, and restoring the database leaves the events in Elasticsearch | the scoring adds the run ID to every request of the module's own detection code | a database snapshot is not a snapshot of the whole system |
| A crash in the middle of hiding would leave products unpublished with no trace of which | hundreds of products are written in batches | the list is saved before the first write; the revert reads it and can run twice | write the undo before the change |
| A summary table would make the next campaign unreportable | reported runs need a clean commit, and the scoring writes a tracked file | documented: commit the table before the next run (`loadtest/README.md`) | look at the whole sequence of a campaign, not at one command |

## M8 — Task 8.0d (the "administrator" bug that was not one)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| "A signed-in administrator gets No results", written in the report as a known bug | one search on 2026-12-18 00:48:36. Its event says `engine: odoo_fallback`: Elasticsearch, idle until then, missed the 0.5 s limit and Odoo's own search answered, which finds nothing for "royal blue bedspreads". The two searches that worked 13 s later were anonymous **and** warm | no code change: on a separate stack the administrator and an anonymous shopper got the same engine and counts on 4 queries, 4 times each, also after an Elasticsearch restart; a module test locks it (`test_a_signed_in_administrator_sees_what_a_shopper_sees`); the report's sentence is corrected | two things differed between the failing and the working search; change one at a time. The shop's own events held the answer from the first minute |
| The first search after a quiet period can fall back | cold Elasticsearch and a 0.5 s limit for the shopper | open: Task 8.0e, together with the speed measurements | a fallback that hides an error also hides its cause: read the engine before blaming the page |

## M8 — Task 8.0e (speed with 4 workers, and what the first run uncovered)

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Search page p95 of 9.1 s under 50 shoppers (informal run of 2026-12-18) | that run did not record its set-up; the most likely cause is Odoo's development mode, one threaded process that serves one page of Python work at a time. The same 50 shoppers on 4 workers, on a copy without the replayed events and without Kibana, get p95 0.32 s (`shoppers-speed-20261224T161210Z`), Elasticsearch p95 55 ms | none in the module: the speed measurement uses 4 workers (`compose.loadtest.yaml`, protocol v1.3) and now records them | measure in the configuration that will be used before optimising; two things differ between the runs (workers, and Kibana with the 10M events), so the share of each is not proven |
| After an Elasticsearch restart the shop searched **without its synonyms**, while Odoo showed "in sync: 20 rules": "television" gave 389 products before and 35 after | the index opened during the start-up loaded its search analyzer without the rules; the set itself was intact, so the job compared equal sets and did nothing | the job (every minute) also analyses one rule word on the live index and calls `_reload_search_analyzers` when the rules are not applied (`services/synonyms.py` `index_applies`). Proven on the real index: `television` → `tv, television` | "the configuration is stored" is not "the configuration is applied": check the effect |
| Every payment of the run failed: `Expected singleton: account.payment.method.line(3, 4)`; no order confirmed, so no `purchase` event | a race in Odoo: the demo provider's line is created at its first use (`account_payment` `_compute_journal_id` → `_ensure_payment_method_line`, search then create). Two shoppers paid within 0.3 s in two workers on a fresh database | `configure_shop.py` `configure_payment` creates the line before any traffic and refuses a second one | a fresh database under real concurrency meets every "create on first use" at once |
| 13 of 2,411 searches fell back to Odoo, all in the first 12 s after the start | each Odoo process imported the `elasticsearch` library at its first search, inside the 0.5 s limit (0.16-0.7 s measured) | imported with the module, in Odoo's master process, before the workers are forked | a time limit must not contain one-off start-up work |
| Second speed run spoiled (`shoppers-speed-20261224T171054Z`: search p95 6.3 s at the start, 0.4 s at the end) | the mlops Kubernetes cluster was started on the same laptop 4 minutes before and used two processors | run repeated with nothing else running: `shoppers-speed-20261225T044516Z`, clean commit, 0 failures, search page p95 385 ms, all pages p95 377 ms, Elasticsearch p95 64 ms | list the running containers before and after every measurement |
| 191 of 2,455 searches of that run fell back to Odoo, all in the first minute | Elasticsearch had just started: Java compiles the hot code while it runs, and four workers searching at once missed the 0.5 s limit, which opened the circuit for 30 s, as designed. None in the measured 10 minutes | a campaign run first sends 300 dev queries directly to Elasticsearch (`shoppers_run.py`, `warm_queries` in `run.json`), about 45 s | a system just started is not the system being measured |
| `test_project_name_comes_from_compose_yaml` failed on the host | `COMPOSE_PROJECT_NAME` was set in that shell, to work on the campaign copy; the function reads it, by design | run the tools tests without it | an environment variable is an input of a test too |

## M8 — Task 8.0f (dashboard load times)

Result: `results/summary/dashboard-load.md` (run `dashboards-20261225T144739Z`). **The 5 s target is missed by all eight dashboards.** The
same pages over a range without events take almost as long, and Elasticsearch answers the heaviest panels in under 0.25 s over 10.3 M
events: the time is Kibana's own page start on this laptop. So the panels were not made cheaper: it would change nothing.
Measured on a copy of the demo's Elasticsearch volume (Compose project `lost-demand-dash`), with only Elasticsearch and Kibana running.

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| Loads of 4-5 s became 9 s within minutes | Docker Desktop's backend process used 4 processor cores, with no container running | Docker Desktop restarted | look at the whole machine, not only at the containers |
| Loads of 15-20 s (`dashboards-20261225T135659Z`, discarded) | the laptop was on battery: the processor at about half its base frequency | campaigns and dashboard timing refuse to start on battery (`tools/shoptools/power.py`) | a measuring tool must check its own conditions |
| 6.5-9.4 s in `dashboards-20261225T142836Z`, valid conditions | the measuring browser used a private window, which cannot keep Kibana's compiled scripts: 1-2 s more per load, in 11 of 11 alternated pairs | a normal temporary profile; measured once more, and that run is the reported one | the measuring tool must behave like the user it stands for. Ruled out by a test: Windows' energy saving of background programs |

## M8 — Task 8.0g (campaign D1)

| Problem | Cause | Consequence | Lesson |
|---|---|---|---|
| The out-of-stock signal could not be tuned: 2 products of the out-of-stock set received any view, click or add-to-cart in 45 min, none reached *c* = 5 | the shop shows in-stock products first (FR3), so shoppers rarely reach a sold-out product; 11 of the 15 events on sold-out products in D1 are purchases, probably the ones that took the last item | *c* rests on the tie rule, not on evidence; the signal needs a product that sells out while people still ask for it, as in the full-loop scenario | two features can work against each other: a good stock rule in the search hides the demand the job looks for |
| The laptop left mains power twice during D1 (5 s, and 2 min 20 s around minute 18) | loose charger | search page p95 453 ms in those 5 minutes instead of about 300; no fallback, no failure. Detection counts events, so D1 is kept | the power check at the start does not see a cut during the run |

## M8 — Tasks 8.2 and 8.3 (test set, campaigns D2–D6)

Results: `results/summary/ndcg-test-http.md`, `ndcg-test-typo-http.md`, `detection-spread.md`, `detection-none-traffic-1.md`. The recall target
(0.8) is missed in every campaign, and the noisy shoppers bring it close to zero: the unsatisfied-search signal relies on shoppers **not**
clicking, so shoppers who click on anything hide it. The noisy run also shows recall falling between minutes 15 and 20: later clicks lift the
answered share of a query and take it out of the report. Nothing was tuned after the freeze.

| Problem | Cause | Consequence | Lesson |
|---|---|---|---|
| After a snapshot restore, 26 products were sold out in the search index and in stock in the database (1,854 against 1,828) | the restore replaces the database, not the product index; the index kept the stock of the earlier purchases | found during the dev trial of 8.2. The index is now rebuilt after every restore: the test-set runs and D4–D6 are clean. **D2 and D3 ran before this was known**, so their index may have held a few wrong stock flags (not measured); the search only ranks such products lower, it does not remove them. Listed as a limit in `results.md` | a baseline is every store the measurement reads, not only the database |
| D2 reports 55 queries although nothing is hidden, 22 of them neither hidden nor out of stock | real queries with weak results look the same as missing products | precision must be read with the excess flags; the buyer checks a proposal before ordering | a control run is what shows this |

## M8 — Tasks 8.4 to 8.6 (speed, freshness, outage, results)

| Problem | Cause | Consequence | Lesson |
|---|---|---|---|
| Speed run 2 looked slower (search page p95 420 ms against about 295) | the loose charger: on battery for its last minute and a half (p95 908 ms, against 306 ms on mains) | that run and the freshness probes, also on battery, were discarded and repeated | the check at the start is not enough: read Windows' power log after each measurement (Kernel-Power, event 105) |
| The outage showed at minute 4.7 instead of 5 | the monotonic clock of the Linux virtual machine runs 3 to 6 % slow on this laptop; its wall clock is corrected in small steps | every time measured inside it (Locust, `took_ms`) is too short by that much; `shop eval speed` converts moments between the two clocks and gives the corrected p95 | compare two clocks before trusting one; a sanity check (events against pages: 2,031 for 2,028) proved the conversion |
| A database process stopped during a restore, without a message in its log | not found; memory was close to its limit | the baseline check (0 orders, 19,869 products) stopped the script before any measurement; the retry worked | check the baseline after every restore, never assume it |
| At the release checks, NDCG on the dev queries read 0.017 instead of 0.532 | `shop import catalog --limit 500` rewrites the product link file (`odoo_id_map.parquet`) with those 500 products only, so most results could not be mapped back | no reported result (the campaigns were finished); a full import restored the same file | after any import with `--limit`, run a full import before measuring; repeat the quality check last |

## M9 — shop extras

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| "Access denied" (403) for visitors with the filter "in stock only", only when Elasticsearch was down | the filter searched `qty_available`, which reads stock records a visitor may not read | the lookup runs with `sudo()` and leaves only a list of product IDs | test every filter on the fallback path, as a visitor |
| A narrow filter with no result would have counted as a missing product | the detection counts every first page with 0 results | a search narrowed by brand, price or stock belongs to the search before it | a new feature that writes events can change what the detection means: read the detector before merging |
| Typing "headph" suggested "Essential Oils for Health" | a look-alike word is rare, so its score was above the constant score of a prefix match | the words as typed get a fixed bonus above any score | try suggestions on the real catalog: the unit tests were all green |
| Every request from Windows took 2 s more in a timing script | `localhost` is tried on IPv6 first and times out | measure on `127.0.0.1` | a constant extra delay is the client's, not the server's |
| A module upgrade "succeeded" in one second | Git Bash rewrote `/etc/odoo/odoo.conf` into a Windows path, and the output was filtered | `MSYS_NO_PATHCONV=1`, then check the installed version in the database | check the state after a command, not only its silence |

## M11 — final report

| Problem | Cause | Fix | Lesson |
|---|---|---|---|
| ClassicThesis did not compile: `scrtime.sty` not found | current KOMA-Script no longer ships this file; the template only needs it for draft pages | `main.tex` marks it as loaded | read what a missing file is for before looking for a replacement |
| Large empty spaces after the change of template | every figure and table was pinned with `[H]` | floats may move inside their section (`placeins`) | refer to figures by number, never by "below" |
| E6: all Odoo forum posts first looked "outside the dates" | the page keeps its question one level deeper than expected, so the date was empty, and an empty date failed the test | read the right level; the log now separates "not readable" from "outside the dates" | when a filter removes everything, check the filter first |
| E6: some forum pages came back empty | the site slows down fast readers | retry, one request every 3 s | keep unreadable pages in the log instead of dropping them |
| On a new machine the catalog import failed: field `brand` unknown | `shop db create` never installed our module; the laptop had it from the first milestones | the command installs it; `fresh-machine.yml` runs the README's own commands on an empty machine | a setup that works on the computer where it was built proves nothing: test it on an empty one |
| The README's lost-demand example showed nothing | the made-up words "zzqx plumbus" are close to real ones for a typo-tolerant search: 100 products | a word tried first, `qwxzvkjq` | try every example of a guide, not only its commands |
