# STATUS

Updated: 2026-12-27 — **Version 1.0 released** (tag `v1.0`): final report, E6 usefulness study and fresh-machine test done; nothing planned

## Current position
- **Task 11.5 — version 1.0** (2026-12-27): final checks passed, `docs/report/notes/M11.md`; changelog, report section 4.9, tools version 1.0.0. Released by
  PR #114 (merge commit fe3ee76). Report, slides, films and raw results: files of the GitHub release `v1.0` (`docs/report/README.md`). Open for the supervisor: the coding in `docs/pilot/e6-needs.csv`.
- **Task 11.1 — fresh-machine test** (2026-12-27, PR #112): README rewritten and tested on new GitHub machines, by a workflow that runs its
  commands and by a separate testing agent in two Codespaces rounds (`docs/setup/ENVIRONMENT.md`). Fixed: `shop db create` now installs our
  module. Not covered: a new Windows computer.
- **Task 11.2 — usefulness study E6** (2026-12-27): `docs/pilot/e6-results.md`. 14 posts, 5 needs: 0 met, 4 partly met, 1 not met; 10 posts ask
  what to reorder, none asks for the searches without results. **To do by the supervisor:** check the coding in `docs/pilot/e6-needs.csv`.
- **M11 — final report** (2026-12-27): M8 results and M9 features added, ClassicThesis design, three M9 screenshots. PDF only on the laptop
  (`docs/report/latex/main.pdf`, git-ignored). No exam, defense or deadline is left (supervisor): quality first.
- **M8 in progress** (plan accepted by the supervisor, 2026-12-24): tasks 8.0a–8.0g before the freeze (8.1), then 8.2–8.6
  (`docs/ai/05_ROADMAP.md`, M8). After M8: M9, M11, E6 study, final report, v1.0.
- Task 8.0a — protocol v1.3 (decisions D14–D19: page-1 rule, threshold grid and rule, speed with 4 workers, dashboards,
  clean commit, new baseline): **merged** 2026-12-24 (PR #87, squash 1ee0a9c), tag `protocol-v1.3`.
- Task 8.0b — campaign profiles: **merged** 2026-12-24 (PR #88, squash 5c5fc2c). Profiles `detection`, `detection-short`, `detection-noisy`,
  `speed`; traffic streams; noisy variant of the shopper model; `requests.csv` and the measured window of the speed run;
  `shop_setup` in `run.json`; `compose.loadtest.yaml` (4 workers). Built with the stack down: unit tests, and a 15 s
  Locust start against the stopped shop. **Not run yet against the real shop** (it would create orders in the demo
  database): first real run after the exam, before D1, including the reading of the Odoo workers in the container.
- Task 8.0c — hide and detection scoring: **merged** 2026-12-24 (PR #89, squash ea22b94), tag `protocol-v1.4`. `shop eval hide --set <set> --apply|--revert`
  (`tools/shoptools/eval/hidden.py`), `shop eval detection --run <run ID> --set <set> [--control <run ID>]`
  (`tools/shoptools/eval/detection.py`): recall, precision, grid of D1, curve every 5 min, misses with reasons, excess flags.
  Protocol v1.4 (D20–D22, approved by the supervisor 2026-12-24; D22: test queries reported in D1 are set aside). The tools
  need the tag `m8-freeze` for `hidden-test` and `none`. Checks: 1,120 tools tests passed (30 new, with a fake shop and a
  fake Elasticsearch), lint, compose config. **Not run yet against the real shop or Elasticsearch** (stack down; `hide`
  changes the shop database): first real use with D1 (Task 8.0g).
- Task 8.0d — "No results" for a signed-in administrator: **merged** 2026-12-24 (PR #90, squash b53cc1f). **Not an administrator bug**: the event of
  that search (2026-12-18 00:48:36) says `odoo_fallback`; Elasticsearch missed the 0.5 s limit on a first search. Not reproduced
  on the campaign stack (4 queries, 4 times each, administrator and anonymous). One module test added, 152 passed; the report's
  source is corrected, **`main.pdf` is not rebuilt**. The slow first search goes to 8.0e.
- Task 8.0e — speed with 4 workers: **merged** 2026-12-25 (PR #91, squash abd2d0b). Diagnostic run `shoppers-speed-20261225T044516Z` (clean commit,
  nothing else running): search page p95 **385 ms** (target < 1 s), Elasticsearch p95 64 ms, 0 failures; the reported figures come
  from Task 8.4. Fixed: synonyms lost after an Elasticsearch restart, library imported inside the first search, payment line
  created twice under concurrency, Elasticsearch not warm at the start of a campaign. Ranking unchanged (0 of 300 dev top 10s).
  **The demo commit ea22b94 does not have the synonym fix**: after starting the demo, change or add one synonym rule in Odoo.
- Task 8.0f — dashboard timing: **merged** 2026-12-25 (PR #92, squash af8087d). `shop eval dashboards`. **Target missed by all 8 dashboards** (medians in
  `results/summary/dashboard-load.md`), also without data: Kibana's own page start; panels unchanged. Measured on the project
  `lost-demand-dash` (volume `lost-demand-dash_es-data`, 3.6 GB, a copy of the demo's; can be deleted when the supervisor agrees).
  Campaigns now refuse to start on battery.
- Task 8.0g — campaign D1 (`shoppers-detection-20261225T150504Z`, develop af8087d, 9,454 searches, 0 failures, 0 fallbacks): table and full grid in
  `results/summary/detection-hidden-dev-traffic-1.md`. The rule picks *a* = 2, *b* = 3, *r* = 0.5. ***c* is undecided by the data**: 2 products of
  the out-of-stock set had any demand, F1 = 0 at 5, 10 and 15; the tie rule gives 15. Hidden products published again (19,869).
- Task 8.1 — freeze (supervisor, 2026-12-25: "Approve, freeze with 15"): *a* = 2, *b* = 3, *r* = 0.5, *c* = 15 are the module's defaults (19.0.0.12.1, ADR-010).
  Tag `m8-freeze` on the merge commit. After it: no change of search, thresholds or shopper models without a new freeze.
- Task 8.3 (D3 only) — **done** 2026-12-25, run `shoppers-detection-20261225T162239Z` (git 4cf3a6f, tag `m8-freeze`): recall **0.522** (236 of 452,
  target 0.8 **missed**), precision **0.744** (67 of 90), F1 0.614; 9,916 searches, 0 fallbacks, 1 failed request of 32,354 (Locust exit code 1).
  Table `results/summary/detection-hidden-test-traffic-1.md`. No excess flags yet: they need the control D2.
- Task 8.2 — **done** 2026-12-26. Test set and test-typo each run once (PR #97 for the tool; runs `ndcg-test-http-20261226T182011Z`,
  `ndcg-test-typo-http-20261226T183344Z`): `results/summary/ndcg-test-http.md`, `ndcg-test-typo-http.md`. **Never run them again.** Misses analysis
  (worst queries per engine) and figures: with 8.6.
- Task 8.3 — **done** 2026-12-26. D2 control, D4, D5, D6: `results/summary/detection-spread.md` and one table per campaign. Recall target 0.8
  missed everywhere; with noisy shoppers almost nothing is found. Hidden products published again after each campaign.
- Tasks 8.4, 8.5 — **done** 2026-12-26: speed and outage `results/summary/speed.md` (targets met), freshness (targets met). One speed run and the first
  probes were on battery: discarded and repeated. The virtual machine's clock is 3 to 6 % slow: see `results.md` §6.
- Task 8.6 — `docs/evaluation/results.md` written. **Scope review (supervisor, 2026-12-26): M9 kept, M10 dropped**, described as future work. Then the
  promotion `develop` → `main` and the tag `m8-evaluation`. The LaTeX report does not have the new results yet.
- **After every restore, rebuild the index** (`uv run shop index rebuild`): the restore does not reset the stock flags in Elasticsearch.
- Task 8.6a — report updated (frozen thresholds, D1, D3, speed, dashboards, ERP parts and access rights) and `docs/report/demo/erp-demo.md`.
- **Evening of 2026-12-25 (supervisor):** only D3 runs, beside the report update and the ERP slides; then the laptop is for the demo video. D2,
  D4–D6, 8.2 (its breakdowns are not written yet; the protocol wants them tried on dev first), 8.4, 8.5 and M9 come after the ERP exam, at full length.
- **Standing order (supervisor, 2026-12-24): "Yes, merge and continue"**: M8 and M9 PRs are merged into `develop` when CI passes, no
  "go" between tasks. Stop for: the freeze (8.1), protocol changes, results that look wrong, the scope review (8.6).
- **M9 — merged into `develop`** 2026-12-27: suggestions (#105), "customers asked for" (#106), filters (#107); module 19.0.0.15.0. The database of the
  campaign stack is upgraded; the demo's database is not (still the demo commit).
- Snapshot `m8-ready` (campaign stack): baseline, module upgraded, index rebuilt, one payment line, 0 orders. Restore takes ~8 min.
- **Campaign stack** (2026-12-24): Compose project `lost-demand-m8` with its own volumes, same ports, so only one stack runs at a
  time. Use it with `COMPOSE_PROJECT_NAME=lost-demand-m8`. It holds `baseline-catalog` restored, the module upgraded (19.0.0.12.0)
  and the index rebuilt. The demo's volumes (`odoo-search-lost-demand_*`) are not changed. **Demo commit: ea22b94.**
- Merged since M7: PR #84 (demo script, informal speed readings), #85 (demo timing), #86 (final LaTeX report, 032141b). The Big
  Data demo film is done.
- Milestone: **M7 released 2026-12-17**: docs PR #81 squash commit 08b9489 on `develop`; release PR #82
  `develop` → `main` merge commit 3f4ec33; annotated tag `m7-replay` (tag object 540ca50 → 3f4ec33, pushed
  2026-12-17). Roadmap M8–M11 paused, explained in `docs/report/notes/perspectives.md`.
- **M6 released 2026-12-17**: docs PR #70 squash commit e058dbc on `develop`; release PR #71
  `develop` → `main` merge commit 2525012; annotated tag `m6-loop` (tag object f6166db → 2525012, checked on
  GitHub 2026-12-17). M5 released 2026-12-16: docs PR #57 squash commit e732b8b on `develop`; release PR #58
  `develop` → `main` merge commit aea610b; annotated tag `m5-shoppers` (tag object 19ebb38 → aea610b, checked on
  GitHub 2026-12-16). M4 released 2026-12-04: docs PR #49 squash commit 9b45047 on `develop`; release PR #50
  `develop` → `main` merge commit a6065df; annotated tag `m4-events` (tag object 3506e73 → a6065df, checked on
  GitHub 2026-12-11). M3 released 2026-11-28 (release PR #41, merge commit 6535414 on `main`, annotated tag
  `m3-search`); M2 released 2026-11-19 (PR #32 4f62925, release PR #33 merge commit 8c7558a, tag `m2-catalog`); M1
  released 2026-11-14 (PR #22, f3926a1, tag `m1-stack`)
- Task 7.5 — M7 milestone note and promotion: **merged and released** 2026-12-17 (PR #81, release PR #82, tag
  `m7-replay`; supervisor "merge and release"). Plan "go"
  2026-12-17, defaults accepted: C1 reduced regression gate on the running stack (items 1, 6, 8, 9, 10 and the tools
  tests; items 2–5 and 7 carried over from the M6 gate, nothing they cover changed since `m6-loop`); C2 one docs PR,
  then the release PR; C3 tag `m7-replay` after the release merge. Gate 2026-12-17: **pass** — doctor 59 OK, 1 WARN
  (disk 38.9 GB), 0 FAIL, `basic`; dashboards 0–7 imported; event freshness p95 1.1 s; events suite 70 passed;
  Locust smoke 129 requests 0 errors; NDCG dev direct `es_tuned` 0.5325 (M6 0.5323); tools 1,063 passed (details
  `docs/report/notes/M7.md`). Docs: `docs/report/notes/M7.md`, `docs/report/notes/perspectives.md` (M8–M11
  explained, demo ideas), `CHANGELOG.md` (`m7-replay`). Supervisor (2026-12-17): two presentations, Big Data on
  Saturday 2026-12-19, ERP the week after; after M7, work continues on the ERP side on a small token budget.
- Task 7.4 — Volume run and dashboard 7 (M7, FR12): **merged** 2026-12-17 (PR #79, squash commit 2947a88 on
  `develop`); manual test passed (supervisor, in Kibana); CI 6 of 6 green. Plan "go" 2026-12-17, defaults accepted: B1 Oct 1–8 at speed 200 (`--max-rate 8000`, lowered to
  3000 on the resumes, below); B2 dashboard 7's time panel uses Kibana's automatic interval (replay time is
  compressed by the speed; `04` §10 updated); B3 dashboard 7 in the tab bar of 0–7, last 30 days, auto-refresh
  30 s, links between it and 0–6 keep the time range only (each side's filter would empty the other); B4 resource
  samples and disk guard inside the replay; B5 `results/summary/rees46-volume.md` committed. Built: dashboard
  "7 · Volume" (`kibana_dashboards.py`, `kibana/dashboards.ndjson` regenerated and imported; filter
  `source: rees46`; replayed events by type over time, stored total, top 10 categories); `replay.py`: a sample
  every 30 s to `resources.jsonl` (heap, node documents and store from `_nodes/stats`, free disk), clean stop
  below the doctor's 20 GB; `uv run shop replay summary [RUN_ID]`. Fixed on the way: the flush deadline now
  counts from when an event joins a request (behind schedule, each request held one event: 45 events/s); the
  summary's rates come from the samples (stopped sessions have no duration). **Volume run**
  `replay-20261217T032659Z`: **10,199,947 stored, 1 already stored, 0 refused, 6,001 sent again; the stream holds
  10,201,396 `rees46` events (target ≥ 10M met)**; mean about 1,900 events/s, store growth 3.32 GB (about 326 B per
  event), heap at most 73 %; numbers in `results/summary/rees46-volume.md` (informal: the campaign measure is M8).
  Four sessions: the first froze after about 3 min (host memory 0.8 GB free of 15.7 GB, Windows paged out the
  Docker VM, Kibana at 534 % CPU; stopped by the agent); the second ran at 45 events/s (flush bug; stopped); the
  third ran at about 2,200 events/s until the supervisor paused for the night (stopped at row 2,596,165); the
  fourth, after the supervisor's "stop the mlops containers, and resume" (the 3 kind nodes and `kind-registry`
  stopped, not removed), finished in 3,828 s. Logs `local/logs/task-7.4-volume*.log`. Checks 2026-12-17 on the final code: `shop test
  tools` 1,063 passed (dashboard 7, sampling, disk guard, summary, replay behind schedule); `shop test events` 70
  passed; lint before each commit. Not run: `shop test module` (module
  unchanged), doctor (no stack change). The mlops-lab containers are still stopped (`docker start` them when
  needed).
- Task 7.3 — REES46 replay engine (M7, FR12): **merged** 2026-12-17 (PR #77, squash commit 02e4d75 on
  `develop`) on the supervisor's "merge"; CI 6 of 6 green (compose, lint, module, tools on Ubuntu and Windows,
  SonarCloud); manual-test details not reported. Plan "go" 2026-12-17, defaults accepted: A1 a resume goes on from "now" (the pause is a gap); A2
  `--resume` without a value takes the latest unfinished run and refuses a changed `--from/--to/--speed`; A3 the
  manual test replays 2019-10-20 10:00–11:00, outside 7.4's range; A4 the manual test watches Discover
  (`source: rees46`), dashboard 7 comes with 7.4; A5 `--speed` > 0, no "max" mode. `uv run shop replay --from
  --to --speed [--max-rate N] [--batch N]` and `--resume [RUN_ID]` (`tools/shoptools/replay.py`): `@timestamp` =
  due time `anchor + (event_time − origin) / speed`, anchor = first event read; bulk requests of `--batch`
  (default 2,000) or after 0.5 s; per event 201 stored, 409 already stored, 400 refused (`refused.jsonl`), 429/5xx
  sent again (3 retries, then stop at the checkpoint); checkpoint `results/replay-<UTC>/checkpoint.json` after
  every answered request, `run.json` with one entry per session; first Ctrl+C stops cleanly (exit 130), a second
  at once; a line every 5 s (events/s, lag, replay time, row). `events.py`: `es_caller(timeout=)` and
  `bulk_create(refresh=)` (defaults unchanged; the replay sends without refresh). Rules added to `04` §7. Module,
  index template, pipeline, roles and dependencies unchanged. Checks 2026-12-17: `shop test tools` 1,052 passed
  (new `tools/tests/test_replay.py`: pacing, rate cap, lag, outcomes, retries, stop and resume, crash resume,
  command, refusals; `test_cli.py` placeholder test on a made-up command, every roadmap command being built);
  `shop test events` 70 passed (1 new: stop after the first request, resume, crash resume on a throwaway stream:
  6 events stored once, 4 answered 409); lint before the commit. Not run: `shop test module` (module unchanged),
  doctor (no stack change). Smoke on real data (agent, 2026-12-17): one minute, `--from 2019-10-20T09:59 --to
  2019-10-20T10:00 --speed 6`, run `replay-20261217T024728Z`: 1,448 stored, 0 refused, lag 0.2 s, 51.2 s of which
  about 41 s skipping 26,916,529 rows; in `shop-events` 1,448 events of that run over 9.8 s of `@timestamp`, ingest at
  most 1.1 s after `@timestamp`; `source: shop` still 15,022 (log `local/logs/task-7.3-smoke.log`). These 1,448
  events stay in the stream (only `elastic` deletes).
- Task 7.2 — REES46 streaming reader and mapping (M7, FR12): **merged** 2026-12-17 (PR #75, squash commit
  d07cd89 on `develop`); manual test passed (run by the agent at the supervisor's request, 2026-12-17: 3 events of
  2019-10-01 with 64-hex sessions and no `user_id`; `--from 2019-10-02T10:00` starts at row 1,735,535; the day
  counted 1,244,245 events in 29.1 s; `--limit 21` and a reversed range refused; `shop test events` 69 passed).
  Plan "go" 2026-12-17, defaults accepted: `session.id` HMAC-SHA256 with `EVENT_HASH_SECRET`; `cart.quantity` 1; `order.id` = `rees46-` +
  16 hex of the session hash, `order.line_amount` = price; preview command kept). Branch `feat/rees46-reader`;
  module, index template, pipeline and dependencies unchanged. `tools/shoptools/data/rees46_reader.py`:
  `iter_events(archive, member, run_id, secret, start, end, start_row)` yields (row, event_time, event) block by
  block from the zip; `event.id` = SHA-256 of file and row (32 hex); unknown types skipped and counted; refuses an
  unsorted file; stops at the first row at or after `end`. `uv run shop data preview rees46 [--from] [--to]
  [--limit 1-20] [--count]` (nothing sent). Mapping choices added to `04` §7. Checks 2026-12-17: `shop test tools`
  1,023 passed (19 new in `tools/tests/test_data_rees46_reader.py`); `shop test events` 69 passed (1 new: the
  mapped fixture rows, all four types, accepted by the real stream's rules and stored unchanged); lint before the
  commit. Not run: `shop test module` (module unchanged), doctor (no stack or data change). Real data: 2019-10-01
  counted 1,244,245 events (= the 7.1 profile); one minute (2019-10-02 10:00) 1,078 events; mapping speed
  22,000–43,000 events/s over three runs of that day (informal, stack running; log
  `local/logs/task-7.2-mapping-speed.log`). Speed fixes on the way (skipping in bulk; no `pc.strftime`; no
  zone-aware pyarrow timestamps on Windows): `engineering-log.md` § M7 Task 7.2.
- Task 7.1 — REES46 acquisition (M7, FR12) [HUMAN part done by the supervisor: Kaggle account, token in
  `~/.kaggle/access_token`]: **merged** 2026-12-17 (PR #73, squash
  commit 70da19c on `develop`); manual test passed (run by the agent at the supervisor's request, 2026-12-17: dry run
  "already fetched and recorded, skipped", doctor `data` 4 OK, profile read, a second profile run changed only the
  profile time (41 s → 50 s, file restored), `git status` without data files). Plan "go" 2026-12-17, defaults accepted: October only, kept
  as the zip Kaggle serves, read as a stream). Branch `feat/rees46-fetch`; module unchanged (19.0.0.12.0); no
  Python dependency added (pyarrow already in the `data` group); Kaggle CLI 2.2.5 through `uvx` (+ `six` 1.17.0,
  undeclared by kaggle 2.2.5, second "go" 2026-12-17). `uv run shop data fetch rees46 [--months oct,nov]
  [--dry-run] [--yes]` and `uv run shop data profile rees46` (`tools/shoptools/data/rees46.py`); pin
  `[datasets.rees46]` in `docs/setup/versions.toml`; doctor `data` section: REES46 archive row. Why October only:
  14.68 GB of CSV for 34.5 GB free (doctor minimum 20 GB). First download attempt failed at the CLI's start
  (`six`), nothing written; log `local/logs/task-7.1-fetch-rees46-attempt1.log`. Kaggle reports the license as
  `copyright-authors`. **Downloaded** 2026-12-17 (second attempt, 1,213 s, about 1.4 MB/s):
  `data/raw/rees46/2019-Oct.csv.zip` 1,732,595,746 bytes, SHA-256 `cb9a926bfe93…` in `data/manifest.toml`, zip CRCs
  verified, CSV inside 5,668,612,855 bytes; log `local/logs/task-7.1-fetch-rees46.log`. **Profile**
  (`results/summary/rees46-profile.md`, 42 s): 42,448,764 events, 2019-10-01 00:00:00 to 2019-10-31 23:59:59 UTC;
  view 40,779,399, cart 926,516, purchase 742,849, **no `remove_from_cart` in October** (`04` §1 foresaw it);
  9,244,421 sessions, 166,794 products, 624 `category_id`, 126 `category_code`; empty `category_code` 31.8 %, empty
  `brand` 14.4 %; **rows sorted by `event_time`** (0 steps back; 93.8 % of rows share the second of the row before);
  **10 million events reached on 2019-10-08** (cumulative 10,199,948 after 8 days). The first profile run crashed
  at its first session-hash compaction (after 64 blocks), nothing written; fixed with a test, log
  `local/logs/task-7.1-profile-rees46-attempt1.log`. Checks 2026-12-17: `shop test tools` 1,004 passed (19 new in
  `tools/tests/test_data_rees46.py`; `test_data_esci.py` and `test_doctor_report.py` adapted to the REES46 row);
  doctor 59 OK, 1 WARN (free disk 32.7 GB < 50 GB), 0 FAIL; lint before the commit. PR #73's first CI run failed
  (`tools` jobs: the doctor called a recorded archive absent from CI's clone FAIL); now WARN "not fetched", as ESCI. Not run: `shop test module`
  (module unchanged). Free disk after: 32.7 GB. Read-only checks for the next tasks: the lost-demand job counts
  `source = shop` only (`services/lost_demand.py:181`); `shop-events` holds about 567 bytes per event now (15,022
  events, 8.5 MB), so 10 million REES46 events would take at most about 5.7 GB (to measure in 7.4).
- Task 6.4b — Regression gate, M6 note, release, tag `m6-loop`: **done** 2026-12-17 (docs PR #70, e058dbc; release
  PR #71, 2525012; tag `m6-loop`) (M6; plan "go" 2026-12-16, defaults
  accepted: item 7 by `shop scenario full-loop --auto`, gate and docs in one PR, item 8 not run (M7)). Branch
  `docs/m6-release`. Regression gate 2026-12-16 (items 1–7, 9, 10) on an isolated stack at develop 65210b6
  (worktree `../worktrees/m6-gate`, Compose project `odoo-search-lost-demand-regress`, empty volumes; real stack
  stopped meanwhile, volumes untouched, restarted after): **pass** — module tests 168 of 168 (`--es`), snapshot
  restore 47 s, import 500 twice (2nd unchanged) and full 866 s, verify 10/10 twice, index 19,869 in 72 s, fallback
  with Elasticsearch stopped (back on it at 104 s), product freshness p95 4.47 s, event freshness p95 1.22 s,
  dashboards imported, **full loop 9 of 9 stages in 19.06 s** (proposal → draft RFQ P00001 → received; run
  `scenario-full-loop-20261216T211631Z`), Locust smoke 139 requests 0 errors, NDCG `es_tuned` 0.5323 vs 0.5320.
  **Not clean:** clean start 309 s (target 300 s); the first search after the full import and index rebuild
  answered HTTP 500 after 172 s (stuck in Odoo's price-range query past the 120 s limit, Elasticsearch silent at the
  same time; the server reloaded; all later searches passed; cause not established). Two gate-script mistakes (no
  module install after `db create`; the restore's typed confirmation) made the first pass fail from item 3: resumed
  on the same stack; details in `docs/report/notes/M6.md` and the engineering log. Logs (not in git):
  `local/logs/m6-gate-20261216.log`, `...-resume.log`, `m6-gate-test-module.log`, script `local/m6-gate.sh` and
  `local/m6-gate-resume.sh`. Regress project removed with `down -v` on it only (supervisor's OK 2026-12-16), with
  the worktree; real stack restarted (healthy in 115 s, doctor 58 OK, 1 WARN disk, 0 FAIL), its volumes untouched. Docs: `docs/report/notes/M6.md`, `CHANGELOG.md` (`m6-loop`),
  report kit (engineering log 6.4b, results index, report outline).
- Task 6.4a — Full-loop scenario (M6, FR8–FR9; split of Task 6.4 accepted 2026-12-16: 6.4a the
  scenario command, 6.4b the regression gate, M6 note, release and tag `m6-loop`): **merged** 2026-12-16 (PR #69,
  squash commit 65210b6 on `develop`); manual test passed. Branch `feat/full-loop-scenario`;
  module unchanged (19.0.0.12.0); no dependency, index, schema or `.env` change. `uv run shop scenario full-loop
  [--auto] [--shoppers 6] [--wait 1800] [--seed]` (`tools/shoptools/scenario.py`,
  `tools/shoptools/odoo_scripts/run_lost_demand_job.py`): choose a product (published, storable, one variant,
  with a vendor, stock >= 1, never proposed; seeded draw) that its name's first 6 words find within 3 result
  pages → 6 scripted virtual shoppers (`traffic: virtual`, run ID in `labels.run_id`) search and click it →
  clicks searchable → it sells out (inventory adjustment to 0, index `free_qty <= 0`) → the job runs once
  through `odoo shell` (`_run_job(trigger="manual")`, so the integration user needs no new rights) → proposal
  → approve → confirm RFQ → validate receipt (the buyer in Odoo, the command polls; or `--auto` over JSON-2:
  `action_approve`, `purchase.order.button_confirm`, `stock.picking.button_validate`) → stock > 0 in Odoo and
  in the index → a probe search finds it and its page sells it. Each stage timed; `run.json` in
  `results/scenario-full-loop-<time>/` (also on failure), table `results/summary/scenario-full-loop.md`.
  **Supervisor's decision 2026-12-16: shoppers click while the product is in stock, then it sells out** (not
  the roadmap's order "out of stock → shoppers search"): sold out, a product comes after every in-stock hit of
  the 1,000 best (FR3 tiered rule), and 0 of 30 products were found within 3 result pages of their own name
  (runs `scenario-full-loop-20261216T192002Z`, `...T192147Z`, failed, stock put back). The detection rule
  needs exactly this order (demand in the window, free stock <= 0 now).
  Checks 2026-12-16: `shop test tools` 985 passed (16 new in `tools/tests/test_scenario.py`); lint passed;
  six real `--auto` runs on `shop`: 1 passed with the first design (`...T191621Z`, 43.6 s, product 10480, its
  first stage 20.6 s while Elasticsearch had node failures), 3 failed (above), then 2 passed with the final
  design (`...T192610Z` 20.6 s; reference `scenario-full-loop-20261216T193209Z` on 2e7007d, **17.9 s**, buyer steps 0.7 s; "-dirty" only
  from the untracked poster folder, see Open issues). Records left on `shop` by the passed runs: runs 15, 16,
  18, proposals 7–9 (ordered), purchase orders P00003–P00005 confirmed, receipts WH/IN/00001–00003 done
  (products 10480, 10481, 10482). Not run: `shop test module` (module unchanged), doctor.
  **Manual test (supervisor, human mode, 2026-12-16): passed.** Run `scenario-full-loop-20261216T193803Z` (git 564a7f9, "-dirty" from the
  poster folder only): product 10483 (stock 5, position 1), 6 shoppers, sold out → beyond page 3, run 19
  proposal 10 (1 unit, Synthetic Vendor 04; 0 add-to-cart, so the heuristic's minimum of 1) → approved
  (P00006), confirmed, receipt WH/IN/00004 validated → stock 1, position 1 again, page sells it. **Loop closed
  in 371.91 s: buyer 353.65 s, the rest 18.26 s**; table `results/summary/scenario-full-loop.md` (now this
  run). Screenshots S6.9–S6.12 taken. The supervisor approved the three other open proposals with it (from
  the Task 6.3 manual test), so draft RFQs P00007–P00009 also exist on `shop` (not confirmed).
- Task 6.3b — Basic "customers asked for" entries (M6, basic FR10): **merged** 2026-12-16 (PR #68, squash commit
  736cf4d on `develop`); manual test passed in the browser pane; `odoo` runs from the main folder again. Branch
  `feat/asked-for-basic`, module
  19.0.0.12.0, no new dependency. `lost_demand.asked_for` (`new → handled | ignored`, `handled → new`), wizard
  `lost_demand.asked_for.handle`; menu Purchase › Lost demand › Customers asked for. Last in each run
  (`lost_demand.asked_for._upsert`): one `query` entry per query with a zero-result or unsatisfied signal (counts
  summed, most distinct shoppers, trend by the detection's rule), one `product` entry per out-of-stock product
  without a vendor (`_propose` now returns their IDs); keyed by kind + key, idempotent; an entry not detected keeps
  its values with "In the latest run" off. Buyers: "Mark handled" (what was done; "Other" needs a note), "Ignore"
  (final in this version), "Reopen" (handled only); a run whose window starts after the handling and detects it
  again sets it back to new (as for dismissals). Run fields "Asked for: new" and "Asked for: back". Access: buyers
  read/write (actions only, no create), shop managers read, administrators delete. Checks 2026-12-16: `shop test
  module` 151 passed three runs in a row (8 new in `tests/test_lost_demand_asked_for.py`; a first run had 1
  failure, a wrong trend expectation in the new test, fixed); `shop test tools` 968 passed, 1 skipped
  (`data/processed` absent in the worktree); compose config OK; module upgrade on `shop` passed (19.0.0.12.0),
  then `docker compose restart odoo`; 0 entries on `shop` until the next run. The `odoo` container was recreated
  from the worktree (`../worktrees/asked-for`) to mount its `addons`: start it again from the main folder after
  the merge. Not run: `shop test module --es`, `shop test events` (no Elasticsearch code changed; the CI runs
  `--es`), doctor.
  **Manual test (agent, browser pane, supervisor signed in as admin, 2026-12-16):** "Run now" → run 12: 27
  signals, 0 proposals, 0 without vendor, "Asked for: new" 20 (21 query signals, one query with both kinds
  merged); the list shows 20 new query entries (count, shoppers, trend, last seen; grouped by status, folded by
  Odoo's default); "zqvortle" → Ignore → Ignored, no button left; "theottle cable" → Mark handled, "Other"
  without a note refused (field required), with a note → Handled, "Reopen" offered; a further "Run now" (run
  14) → 0 new, 0 back, the handled entry stays handled. Database: 18 new, 1 handled, 1 ignored. Found and fixed:
  an empty "Action taken" label on ignored entries (form only; module upgraded again, `shop test module` 151
  passed). Not shown in the browser: a vendor-less product entry (none on `shop`: all 6 out-of-stock products
  have a vendor; covered by module tests) and a handled entry coming back (needs a later window; module test).
- Follow-up of Task 6.3 — **crons of the throwaway test database** (2026-12-16, side session): **merged**
  2026-12-16 (PR #66, squash commit d63b389 on `develop`; CI green, all 6 checks). Branch `fix/cron-test-db`
  (deleted). Other machines: `docker compose build odoo`, then `docker compose up -d odoo`, once. Cause: Odoo 19's cron threads run the
  jobs of `config['db_name'] or list_dbs(True)` (`odoo/service/server.py:99-100`), and `dbfilter` does not apply
  to them, so the development server ran every cron of `shop_test` during the module tests. The real product
  index, synonyms and event stream were never written from `shop_test` (`serves_the_shop`). Fix:
  `docker/odoo/server_database.py` (via `entrypoint.sh`) starts the server with `--database <ODOO_DB_NAME>` once
  that database exists and is initialized (never a blank auto-created one), and with `--max-cron-threads=0`
  before (supervisor's decision 2026-12-16, after the first CI run failed: the CI has no shop database);
  `shop db create`/`reset` restart odoo at the end (step 5/5); `shop test module` refuses to run when the
  server has neither (`require_isolated_server`). Needs an image rebuild and a recreate of `odoo` (done on
  this laptop 2026-12-16). Checks 2026-12-16: `shop test module` 143 passed three runs in a row
  (226 s, 201 s, 201 s), 0 `shop_test` lines in the development server's log over the three runs, crons still
  running on `shop`; after the CI change, one more run: 143 passed, 0 `shop_test` lines; `shop test tools` 968
  passed, 1 skipped (`data/processed` absent in the worktree); compose config OK. In the container, the start
  helper gives `--max-cron-threads=0` for a missing database. Not run here: `shop test module --es` (the CI
  runs it), doctor; the restart step of `shop db create`/`reset` (unit-tested only: would need a missing or
  dropped shop database).
- Task 6.3 — Restock proposals and draft RFQs (M6, FR9): **merged** 2026-12-16 (PR #65, squash commit 3b8e19b on
  `develop`); manual test passed in the browser pane. Branch `feat/restock-proposals`, module 19.0.0.11.0, dependency
  `purchase_stock` (replaces `purchase`; already installed on `shop`). `lost_demand.proposal` (`draft → approved →
  ordered`, `draft → dismissed`), wizard `lost_demand.proposal.dismiss`, `services/restock.py` (suggested quantity,
  `04` §8.3: `max(vendor minimum, ceil(add-to-cart × 14 / window days), 1)`). The job proposes once per out-of-stock
  product with a vendor (`_select_seller`); none while the product has an open proposal (to decide, approved, or
  ordered and not received; a cancelled RFQ closes it) or one dismissed within the run's window. "Approve" (buyers)
  puts proposals on a draft RFQ per vendor (Origin "Lost demand"; only RFQs this module made are extended), never
  confirms; `ordered` follows the buyer's confirmation. "Dismiss" asks a reason ("Other" needs a note). Menu
  Purchase › Lost demand › Restock proposals (grouped by vendor). **Supervisor's decisions 2026-12-16:** vendor-less
  products get no proposal and are counted on the run (the asked-for entry is Task 6.3b); only module-made draft
  RFQs are extended; "open" as above; a dismissal blocks the product for one detection window (found during the
  manual test: without it the hourly job would propose a dismissed product again). Checks 2026-12-16: `shop test
  module` 143 passed (9 new in `tests/test_lost_demand_proposal.py`); `shop test tools` 941 passed (13 new in
  `tools/tests/test_restock.py`); module upgrade on `shop` passed (19.0.0.11.0). A first module-test run had 6
  failures: the development server's cron thread runs crons on `shop_test` too (Odoo's cron database list ignores
  `dbfilter`) and had stored a real run before the tests; the job tests now start from empty tables (the root cause
  is a follow-up; it also makes `test_index_sync` fail now and then, seen once). **Manual test (agent, browser pane,
  supervisor signed in as admin):** "Run now" → 6 proposals (6 vendors, one each), 0 without vendor; approve two
  (vendors 02 and 03) → two draft RFQs P00001 (7 units, 25.04) and P00002 (10 units, 41.53), Origin "Lost demand",
  status RFQ; dismiss without a reason refused ("Missing required fields"), with "Demand not credible" → dismissed;
  a further run → 0 new proposals. Real records on the development database: 2 draft RFQs, 6 proposals (2 approved,
  1 dismissed, 3 to decide). Not shown in the browser: two proposals of one vendor on one RFQ (no such pair in the
  data; covered by a module test).
- Task 6.2 — Odoo models and scheduled job (M6, FR8): **merged** 2026-12-16 (PR #64, squash commit c56f37a on
  `develop`). Branch `feat/lost-demand-job`, module 19.0.0.10.0, new dependency `purchase` (supervisor's "go, with
  purchase", 2026-12-16; already installed on `shop`). `lost_demand.run` (`running → done | failed`; window,
  thresholds, what was read, counts, duration, error) and `lost_demand.signal` (one per kind + key, `unique(kind,
  key)`; `active → resolved` when a run no longer detects it and its last event is before that run's window; active
  again if detected again), `models/lost_demand_run.py`, `models/lost_demand_signal.py`. Hourly cron
  (`_cron_detect`) and "Run now" (runs list, shop managers and administrators). Run lock: `try_lock_for_update` on
  the system parameter `website_sale_lost_demand.lost_demand_job_lock` (data); a second run writes nothing. Views
  and menus: Purchase › Lost demand (Signals for buyers and shop managers; Runs for shop managers), Website ›
  Reporting › Lost demand (shop managers). Read-only for every group; administrators may delete. **Changes from the
  plan** (accepted by the supervisor 2026-12-16): no intermediate commit (one transaction per run: a commit would release the lock, and a crash
  leaves nothing half written), so `running` is never seen from outside; a signal not detected but not yet resolved
  keeps the values of its last detection with "In the latest run" off (not value 0, which would read as "no
  demand"); buyers may also read runs (the signal form links to them); the lock is a system parameter row, not a new
  model. Checks 2026-12-16: `shop test module` 134 passed (6 new in `tests/test_lost_demand_job.py`; a first run had
  1 error, an `HttpCase` page timeout in `test_events` while `shop test tools` ran at the same time, and did not
  include the new file; both fixed, rerun alone); `shop test tools` 928 passed; compose config OK; doctor 58 OK, 1
  WARN (free disk 33 GB, as before); module upgrade on `shop` passed (19.0.0.10.0), then `docker compose restart
  odoo`. Informal reading (development database, not a reported result): the cron ran at once after the restart
  (run 1, 13:27:28 UTC, 27 signals in 3.2 s: 6 zero-result, 15 unsatisfied, 6 out-of-stock); two runs by hand on
  the same window gave 27 signals, 0 new, 0 resolved. Not run: `shop test module --es`, `shop test events` (no
  Elasticsearch code changed).
  **Manual test run by the agent in the browser pane** (supervisor signed in as admin, 2026-12-16): "Run now" first
  failed ("Oops", `TypeError: action_run_now() takes 1 positional argument but 2 were given`): a list header button
  sends the selected IDs as the first argument (`odoo/service/model.py::call_kw`), and the method was `@api.model`;
  the unit test had called it directly. Fixed (no decorator; the test now calls it through `call_kw` like the web
  client). Retest: "Run now" opens the run's form, Done, 27 signals, window Dec 9 → Dec 16; signals list read-only
  (no New), grouped by kind with Active on; signal form links its product and runs. Two cosmetic fixes found there:
  run names were in UTC while the fields show local time (now `format_datetime` in the user's time zone), and group
  rows summed values and shoppers across signals (now no aggregate). Menus and read access per user, checked in
  `odoo shell` with temporary users rolled back: buyer → Purchase › Lost demand › Signals only, reads signals;
  shop manager (with or without other rights) → Website › Reporting › Lost demand (Signals, Runs), reads both;
  plain employee → no menu, no read. All pass. After the fixes: module upgrade on `shop`, Odoo restarted, `shop
  test module` 134 passed. Not changed: run thresholds and "read from Elasticsearch" show as raw JSON on the run form.
- Task 6.1b — detection service (M6, FR8): **merged** 2026-12-16 (PR #62, squash commit c11738f on `develop`).
  Branch `feat/lost-demand-detection`, module 19.0.0.9.0. `services/lost_demand.py` (pure: composite aggregations,
  the three rules of `04` §8.2, trend against the previous window) and `lost_demand.detector` (no table;
  `_detect(end=None)` from `odoo shell`; `admin_call`, read only on `shop-events`; stock = the product index's
  `free_qty`, storable products only); eight thresholds in Website › Settings › "Lost-demand detection" (system
  parameters `website_sale_lost_demand.detect_*`, checked by a constraint). **Supervisor's decision 2026-12-16:** a
  search is its page 1 for the unsatisfied signal (later pages of the same session and query belong to it; an
  answer on any page within 120 s of that page counts); recorded in `04` §8.2, not yet in the protocol (see
  "Waiting"). Tests: 40 pure (`tools/tests/test_lost_demand.py`, crafted scenario `lost_demand_cases.py`), 2 on
  the real cluster (`test_lost_demand_es.py`, same signals as the in-memory index; added to `shop test events`), 6
  module tests. Checks 2026-12-16: `shop test tools` 928 passed; `shop test events` 68 passed; `shop test module`
  126 passed; `--es` 143 passed; compose config OK; module upgrade (`-u`) on `shop` passed (19.0.0.9.0). Informal
  reading (development database, 7 days ending 2026-12-16 04:39:55 UTC, mostly virtual traffic): 5,301 search pages
  and 1,920 products read in 4.4 s; 5 zero-result, 15 unsatisfied and 6 out-of-stock signals. Not a reported result.
  Manual test run by the agent in the browser pane (supervisor signed in, 2026-12-16): settings block shows the 8
  defaults; window 0 refused on Save (discarded, no parameter stored); `zqvortle` searched 3 times from 2 sessions →
  `_detect()` gives a zero-result signal, value 3, sessions 2, trend `up`. All pass. At the supervisor's request the
  refusal now names each wrong field by its label ("Window (days)" ...), not the service's name (`window_days`);
  `shop test module` 128 passed after the change.
- **6.1a — search ID on add-to-cart events** (M6, FR6 for FR8): **merged** 2026-12-16 (PR #60, squash commit
  f9931be on `develop`; branch deleted). Manual test run by the agent in the browser pane at the supervisor's
  request (after `docker compose restart odoo` to load the code): search `windex` → click result 2 → add:
  `add_to_cart` carries the search's `search.id`; product from a category page → add: no `search`; quantity
  raised on the cart page: no `search`. All pass. CI's first `lint` failed (extra blank line at the end of
  `engineering-log.md`, edited after the local lint run); fixed in 77c015a. Supervisor's decision 2026-12-16 (Task 6.1 plan): add
  `search.id` to cart events so the unsatisfied signal can count "no click **or add-to-cart**" (`04` §8.2); Task 6.1
  split into 6.1a (this) and 6.1b (detection service). A click stores `[template ID, search ID]` in the shopper's
  Odoo session (at most 20 products); `/shop/cart/add` (and `quick_add`) reads it into each `add_to_cart`. No
  mapping or pipeline change (`search.id` already in the template); module version unchanged (controllers only).
  Docs: `04` §7, `01` §9, report kit (`odoo-overrides.md`, `engineering-log.md`, `report-outline.md` 6.1a).
  Limits: cart events before this change have no ID; adds from the cart page, reorder and the shop grid without
  a product-page click carry none.
- Task 5.4 — Milestone note and promotion: **done** 2026-12-16 (PR #57, e732b8b; release PR #58, aea610b; tag
  `m5-shoppers`). Branch `docs/m5-checkpoint`. Regression gate 2026-12-16 (items 1–6, 9, 10) on an isolated
  stack at develop b7bc541: **all pass** (clean start 204 s, module tests 131 of 131, restore 71 s, import and verify,
  search and fallback, product and event freshness p95 about 1 s, dashboards, Locust smoke 0 errors, NDCG `es_tuned`
  0.5321 vs 0.5320); details in `docs/report/notes/M5.md`. Two gate-script mistakes (verify without `--limit`,
  searches without the load-test key) re-checked by hand after the gate; logged in the engineering log. Real stack
  restarted after the gate, volumes untouched; regress project removed (`down -v` on it only) with its worktree.
- Investigation of the 4-worker stall: **merged** 2026-12-16 (PR #56, squash commit b7bc541 on `develop`) after
  the supervisor's manual test. Branch `spike/workers-stall`. New tool
  `uv run shop shoppers watch-db --seconds N` (`tools/shoptools/pg_watch.py`, 13 tests): every 2 s, what Odoo's
  database sessions wait on (`pg_stat_activity`, `pg_locks`, SQL with every literal replaced by `?`), and a SIGQUIT
  stack dump of the Odoo workers when a transaction passes 45 s or `/web/health` misses twice (Odoo's own
  `dumpstacks`; workers keep running, checked). Reproduction 2026-12-16, Odoo `--workers=4` (temporary override,
  not committed; development setup restored after, one threaded process, shop 200): load
  `shoppers-load-20261216T003905Z` with `pgwatch-20261216T003825Z`: 1,730 requests, 11 failures; search page
  p50 0.70 s, **p95 133 s**; three stalls (00:43:40–00:45:40, 00:45:53–00:47:53, 00:48:11–00:50:11 UTC), each
  ending with all 4 HTTP workers killed at 120 s. **Cause (established):** no lock waits at all (0 lock requests not
  granted in 380 samples); the stuck sessions are `idle in transaction`, i.e. Odoo is busy outside the database.
  The stack dumps show all 4 workers in `/payment/status/poll` → `_post_process` → `sale.order.action_confirm` →
  `_send_order_confirmation_mail` (`.odoo-src/odoo/addons/sale/models/sale_order.py:1239`) → mail template PDF
  attachment → `_run_wkhtmltopdf`. wkhtmltopdf loads the report CSS from Odoo itself (`127.0.0.1` →
  `/web/assets/…`, 101 such requests in the log), which needs a free HTTP worker: when every worker renders a PDF at
  the same time, none is left to serve the CSS, and they wait until the watchdog kills them (a known prefork
  deadlock; threaded mode has no worker limit, so it never happens with `workers = 0`). The `mail_followers`
  duplicate key of the first reading is a side effect (payment cron and a poll retried the same order; both check
  `is_post_processed` without a row lock). 12 paid orders of this run were still `draft` after it (their
  confirmation was killed); Odoo's payment cron retries them (`_cron_post_process`, 4 days). **Fix (supervisor's decision 2026-12-16):** Odoo's own
  system parameter `sale.async_emails` = True, set by `configure_shop.py` (`configure_order_emails`, 2 tests) for new
  databases and applied once to the development database with `odoo shell` (checked: parameter True, cron
  `sale.send_pending_emails_cron` active). The confirmation e-mail and its PDF are then made by that cron, not in
  the shopper's request (`_send_order_notification_mail`, `sale_order.py:1260`). **Re-measured** with 4 workers,
  same profile: `shoppers-load-20261216T005939Z` with `pgwatch-20261216T005918Z`: **6,011 requests, 0 failures, no
  worker timeout; search page p50 0.32 s, p95 2.0 s** (before: 1,730 requests, p50 0.70 s, p95 133 s); product
  page p50 0.10 s, p95 1.4 s; 187 paid orders, all `sale`. 1 lock wait in 390 samples. The cron hit 32
  `could not serialize access due to concurrent update` on the guest's `res_partner` (the shopper's next request
  writes it at the same time); Odoo rolls back and retries: all 187 e-mails made, queue empty after the run.
  Informal reading, not E3. Odoo restored to `workers = 0` after (shop 200). **Manual test (agent, with the
  supervisor, 2026-12-16)** found a gap: a lone guest order (S01627, browser pane) had its e-mail run fail on the
  same conflict, and Odoo does not retry early (the cron is daily; a triggered run leaves a future `nextcall`,
  `base/models/ir_cron.py::_reschedule_later`), so the e-mail would have waited until 19:33 UTC. **Fix
  (supervisor's decision):** `configure_order_emails` also sets the cron to every minute with `nextcall` = now.
  Retest S01628: first run failed on the conflict at 01:28 (before `nextcall` was set), e-mail with its PDF made
  at 01:31:22 by the next minute run; the cron keeps running each minute (checked to 01:35). In development mode
  too, order e-mails now go by cron, up to about a minute after the order.
- Task 5.3 — Run profiles and reports (M5, FR11): **merged** 2026-12-16 after the supervisor's manual test (PR #55,
  squash commit 019334e on `develop`). Branch `feat/shoppers-profiles`. `uv run shop shoppers run --profile smoke|load` runs on Windows
  and starts Locust in WSL (`wsl.exe --exec`, `wslpath`); profiles in `loadtest/profiles.toml` (smoke 5 × 2 min,
  load 50 × 10 min; detection and speed refused until M8); `results/shoppers-<profile>-<UTC time>/` with Locust's
  CSV, `report.html`, `stats.json`, `locust.log` and `run.json`. **Informal readings (2026-12-15/16, Odoo
  `workers = 0`, the development setup):**
  - smoke `shoppers-smoke-20261215T230027Z`: 128 requests, 0 failures; search page p50 320 ms, p95 400 ms
    (earlier smoke `…T224649Z`: 145 requests, 0 failures, p95 470 ms).
  - load `shoppers-load-20261215T224918Z`, 50 shoppers, 593 s: 3,824 requests, 1 failure (the status poll's
    "retry" answer, now handled as the browser does); **search page p50 2.0 s, p95 25 s**; product page p95 16 s;
    124 checkouts, 123 orders with purchase events (135 events). Far from the 1 s target, as expected of one
    threaded Odoo process: `01` §5.3 plans 4 workers for load tests on this machine, and the speed measurement (E3,
    M8) sets them first (protocol §7). Not a reported result.
  - **load with Odoo workers = 4** (`01` §5.3; supervisor's request 2026-12-16; temporary Compose override in the
    agent's scratch folder, `--workers=4`, repository unchanged; development setup restored after the run and
    checked: one threaded process) `shoppers-load-20261215T231931Z`: 3,146 requests, 10 failures (0.3 %);
    **search page p50 0.70 s, p95 9.6 s** (vs 2.0 s and 25 s threaded); product page p50 0.40 s, p95 8.6 s. Odoo
    peak memory 946 MiB of 1.5 GiB, PostgreSQL 647 MiB of 1 GiB. **A 4-minute stall** (23:22–23:26 UTC): all 4 HTTP
    workers blocked, killed by Odoo's 120 s limit (`WorkerHTTP … timeout after 120s`), their replacements blocked and
    killed again, both cron workers too; the 10 failures are the dropped connections (8 status polls, 1 address
    submit, 1 cart add). At its end the payment cron (`_cron_post_process`) and a status poll confirmed the same
    order S00795 (duplicate key in `mail_followers`). Cause found on 2026-12-16 (see the current task above): PDF
    rendering of the order confirmation e-mail deadlocks the workers; not lock waits as first suspected. No data lost: all
    174 recent payments have a confirmed order. Without the stall the search page median is under the 1 s target
    but its p95 is not. To investigate before the speed measurement (M8).
  - Locust's 600 s run time ended after ≈ 558 s by its own log (WSL clock under load?); `run.json` records the
    measured duration. A checkout running at the end of a run can miss its last steps in the statistics (cause not
    fully established); every paid order is still confirmed by Odoo.
- Task 5.2 — Cart and checkout flow: **merged** 2026-12-15 after the supervisor's manual test (PR #54, squash
  commit 83f8092 on `develop`). Branch `feat/shoppers-cart-checkout`. After a click the shopper adds one unit by label (E 0.35,
  S 0.15, C 0.10, other 0.02) if the page sells it; a visit that ends with a cart checks out as a guest (0.4)
  with the demo provider, through the same requests as the browser (traced by script 2026-12-15; routes and
  Odoo source in the `loadtest/locustfile.py` docstring). No fallback route needed, no module change. Synthetic
  guests (`Virtual shopper N`, `…@example.com`, Springfield IL). Agent smoke run 2026-12-15 (5 users, 180 s,
  from WSL, run ID `task52-smoke-20261215T215129Z`): 198 requests, 0 failures; 65 searches, 67 clicks, 20 cart
  adds, 5 checkouts that each landed on `/shop/confirmation`; Elasticsearch: 65 `search`, 67 `click`, 20
  `add_to_cart`, 6 `purchase` (S00293, S00297, S00298, S00300 ×2, S00305), all `virtual`; the 5 orders are
  `sale` in Odoo (read-only query). `/payment/status/poll` takes ≈ 2.9 s (Odoo's confirmation). Informal, not a
  reported result. Dev database after the agent's runs: 120 `sale` and 189 `draft` orders (carts never paid,
  from all manual and virtual tests); confirmed virtual orders reserve stock (accepted by the supervisor
  2026-12-15: a baseline snapshot is restored before every measured campaign, protocol §5.3).
- Task 5.1 — Shopper model and search/click flow: **merged** 2026-12-15 after the supervisor's manual test (PR
  #53, squash commit 0f24c5b on `develop`). Branch `feat/shoppers-search-click`. `tools/shoptools/shoppers.py` (decisions, 17 tests),
  `loadtest/shopper_model.toml`, `loadtest/locustfile.py`; Locust 2.47.0 in a new `load` group, run from WSL
  (supervisor, 2026-12-15; `loadtest/README.md`). Agent smoke run 2026-12-15 (2 users, 90 s, from WSL, run ID
  `task51-smoke-20261215T210932Z`): 17 searches and 18 clicks, 0 failures; Elasticsearch has exactly 17 `search`
  and 18 `click` events for that run ID, all `traffic: virtual`, 17 sessions. Informal, not a reported result
  (speed readings come with Task 5.3 profiles).
- Previous task: **4.8 — Kibana dashboards upgrade** (added 2026-12-11 by the supervisor, at the professor's request,
  before M5; see "Decisions since last milestone") — state: **done**: manual test passed and merged by the supervisor
  2026-12-12 (PR #51, squash commit d91d024 on `develop`; branch deleted). Ships with the M5 release.
  Branch `feat/kibana-overview` (first commit 7c7eb44 = the 2026-12-11 handoff), PR #51 (commit 3c5d4f6). Built: "0 · Overview" (tiles,
  bullet gauges, ordered Vega funnel, collapsible sections), dashboards 1–6 restyled, Canvas wall screen. **Redesign
  2026-12-12** (the academic supervisor found the first look unprofessional: text band, loud colours, cards): design
  mockups approved by the supervisor (light and dark, report kit S4.17), then no text band (tab bar; details in
  each panel's ⓘ description), neutral tiles without trend shading, one accent colour, bullet gauges with quiet
  bands, plain tables, one colour set validated on Kibana's light and dark themes, engine donut → bar chart.
  Checked in the browser at desktop width, dark theme, all 7 dashboards; light theme on the overview.
  Kibana's default theme set to light (Advanced setting `theme:darkMode` = `disabled`, supervisor 2026-12-12;
  Kibana's own default is `system`); each user can still choose in Profile › Appearance. Checks
  2026-12-12: `shop lint` passed; `shop test tools` 810 passed; `shop test events` 66 passed; `kibana build --check`
  up to date. Dashboards as code (`uv run shop kibana build [--check]`,
  `tools/shoptools/kibana_*.py`). Checks 2026-12-11: `shop lint` passed; `shop test tools` 807 passed; `shop test
  events` 66 passed (+11 in `tools/tests/test_kibana_es.py`); `kibana build --check` up to date; doctor 59 OK,
  0 WARN (free disk 50.0 GB, 42.3 GB earlier the same day); `docker compose config` OK. Clean import into an empty space **not done**: the space
  `import-check` no longer exists, and Kibana 9.5 imported into it anyway (objects nobody sees; the agent deleted
  those 10 copies). `shop kibana import --space` now refuses a missing space
- M4 order done: 4.1 → 4.2 (spike) → 4.3 → 4.4 → 4.5 → 4.6 → wake-up fix → 4.7; extra Task 4.8 added 2026-12-11.
  The shop-owner interviews (Tasks 1.6 and 11.2) are cancelled (2026-12-11, see decisions)
- Task 4.7 done 2026-12-04: gate on an isolated stack (results in `docs/report/notes/M4.md` and
  `docs/report/kit/results-index.md`), M4 note, CHANGELOG entry `m4-events`; PR #49 merged as above
- Wake-up fix merged 2026-12-04: PR #48, squash commit bb8a99c on `develop`, 6 checks green, manual test passed
  2026-12-04 (agent: 50/50 events, max 1.96 s)
- Task 4.6 merged 2026-12-04: PR #47, squash commit 31b62ad on `develop`, 6 checks green, manual test passed
  2026-12-04 (run by the agent at the supervisor's request); recorded with `--timeout 90` (option A)
- Task 4.5 merged 2026-12-03: PR #46, squash commit a9cd356 on `develop`, 6 checks green, manual test passed
  2026-12-03; the test space `import-check` was deleted by the supervisor (2026-12-04, only `default` left)
- Task 4.4 merged 2026-12-03: PR #45, squash commit 721dfb3 on `develop`, 6 checks green, manual test passed
  2026-12-03
- Branches: GitHub deletes a PR's branch when it is merged (repository setting "Automatically delete head
  branches" on; seen 2026-12-03 with PR #46). On GitHub only `develop`, `main` and `spike/event-pipeline` are
  left (checked 2026-12-03); local copies of every merged branch are kept (`feat/kibana-dashboards`,
  `feat/cart-events`, `feat/search-events`, `chore/event-pipeline-decision`, …). Supervisor (2026-12-03): leave
  them as they are. `spike/event-pipeline` (spike code, never merged): local and remote
- Task 4.3 merged 2026-12-02: PR #44, squash commit 943fa5d on `develop`, 6 checks green, manual test passed
  2026-12-02
- Task 4.2 merged 2026-12-02: PR #43, squash commit 573210c on `develop`, 6 checks green
- Task 4.1 merged 2026-12-01: PR #42, squash commit 733ff0a on `develop`, 6 checks green
- The supervisor approved the M3 video (`local/m3-video.mp4`, not in git). The M3 demo is **accepted** (supervisor,
  2026-12-01)
- Merged branches still present locally (never deleted without the supervisor): `docs/m3-checkpoint`,
  `feat/baseline-search`, `feat/catalog-availability`, `feat/catalog-import`, `feat/catalog-stock`,
  `feat/slice-enrichment`, `feat/slice-query-sets`, `feat/synonyms`, `feat/event-stream`
- Local checkout: ESCI in `data/raw/esci/` (3 files, verified); the supervisor's
  interim demo script `docs/report/notes/M3-demo.md` stays local and untracked (never committed unless asked;
  listed in `.git/info/exclude`, local only)
- Repository: https://github.com/akramnemri/odoo-search-lost-demand (public, default branch `develop`)

## Milestone 0 exit check (2026-10-28)
- `uv run shop doctor` (M0 sections): 30 OK, 5 WARN, 0 FAIL — WARN = 4 stack images not pulled, `.odoo-src/` missing
  (both expected before M1)
- `docs/setup/VERSIONS.md` approved by the supervisor (ADR-018 accepted)
- Scaffold, `shop` CLI, doctor and CI merged into `develop` (PRs #1–#5); CI green on `develop` after the merge
- CI green on PR #5: `lint`, `tools (ubuntu-24.04)`, `tools (windows-2025)`; failure demonstrated on PR #6 (closed)
- `main` still holds only the prompt pack: the first promotion `develop` → `main` is Task 1.7 (tag `m1-stack`)

## Environment
- Doctor: 55 OK, 1 WARN (free disk 33.6 GB), 0 FAIL, 2 SKIP — 2026-11-20 after the Task 3.3 live checks (one run
  about 2 min after restarting Elasticsearch showed 3 FAIL "no answer" on its Elasticsearch checks; the next run
  was clean, cluster healthy); 55 OK after the Task 3.2 manual test (new check `product
  changes waiting`) (54 OK earlier that day; 52 OK, 1 WARN, 3 SKIP on 2026-11-19) (72 GB on 2026-11-14 after the supervisor freed
  space)
- Stack: `uv run shop up|down|status|logs`; `compose.yaml` (project `odoo-search-lost-demand`); clean start from empty
  volumes healthy in 94 s; `shop up` from stopped 66–82 s; images pulled 2026-10-29 (2.34 GB compressed)
- Memory measured 2026-10-29 (no data yet), table in `01_ARCHITECTURE.md` §5.3: standard stack ≈ 3.9 GiB peak
  (Elasticsearch 2.7/3 GiB, Kibana 1.16/1.5 GiB); lowmem ≈ 2.7 GiB (Kibana 0.9/1 GiB); lowmem without Kibana ≈ 1.6 GiB
- RAM profile: `standard` — 16.9 GB RAM; Docker 8.3 GB / 4 CPUs (`.wslconfig` memory=8GB, decimal GB as in the docs),
  shared with another project's running stack (≈ 0.45 GiB used)
- Stack versions (approved): Odoo `19.0-20261015` (Python 3.12.3, confirmed 2026-10-29), PostgreSQL `16.15-trixie`, Elasticsearch/Kibana `9.5.5`,
  client `elasticsearch==9.5.1`, host Python 3.12 — `docs/setup/VERSIONS.md`
- Tools: Git 2.51, Git LFS 3.7, gh 2.102 (logged in), uv 0.13.6, Docker Desktop 4.60.1 (kept, no update), Compose v5.0.2,
  WSL 2.6.3, PyCharm 2026.2.3 (Pro **trial until 2026-11-14**). `vm.max_map_count` = 1048576. Ports 8069/8072/9200/5601/8089
  free (native Odoo 17 service stopped, start type Manual)
- Repository: Windows drive, path with spaces (`...\Lost Demand (ERP+ Big Data)\odoo-search-lost-demand`), kept by
  supervisor decision; repository-local git `core.autocrlf=false`, `core.longpaths=true`; `.gitattributes` forces LF
- WSL (Ubuntu, Python 3.12, uv) runs Locust (Task 5.1, 2026-12-15): environment `~/.venvs/odoo-search-lost-demand`
  (244 MB with the default groups), never the repository's Windows `.venv`; WSL reaches the shop at
  `localhost:8069` (not `host.docker.internal`)
- Agent note: the Claude desktop app redirects its writes under `%APPDATA%`/`%LOCALAPPDATA%` to a private folder
  (MSIX). Anything that must be visible outside the app (managed Python, global tool installs) is installed by the
  supervisor from a normal terminal (`docs/setup/TROUBLESHOOTING.md`)

## Data state
- ESCI: in `data/raw/esci/` (1,161,827,075 bytes, Apache-2.0, `amazon-science/esci-data@7916cdf`), size and SHA-256
  verified against the pins, recorded in `data/manifest.toml` (2026-11-14; the download took 86 min at 0.1–0.5 MB/s).
  Profile `results/summary/esci-profile.md`: `us`/`small_version = 1` = 20,888 train + 8,956 test queries, 601,354
  judgments (median 16 per query), 482,105 distinct judged products; all small_version cells: 48,300 queries,
  1,118,011 judgments (matches ESCI's published figures). Profile: 8 s, peak 277 MiB working set
- Slice (Task 2.3a, 2026-11-14): `data/processed/` holds dev 300, test 700, test-typo 700 (17 unchanged), qrels
  20,117, catalog **19,869 products**; 0 test candidates removed as duplicates of dev; every query has an E judgment.
  Two runs gave identical SHA-256 (`results/summary/slice-report.md`); 12–21 s, peak 639 MiB working set.
  Shop catalog (Task 2.3b, same command): `products.parquet` 19,869 with SYNTHETIC category (91.5 % not "Other"),
  price (median $23.99), stock, 20 vendors; hidden-test 140 test queries → 1,081 products (5.4 %), hidden-dev 60 dev
  queries → 508 (2.6 %), out-of-stock 1,828; `results/summary/enrichment-report.md`. Full build 16–24 s, peak
  687–754 MiB; two runs identical, 2.3a hashes unchanged
- REES46: not yet (13.67 GB; usage rules in ADR-012)
- Odoo source copy: `.odoo-src/odoo/` from `odoo:19.0-20261015` (Odoo `19.0.post20261015`), 38,948 files, 409 MB,
  translations (`*.po`) excluded, 19 font symlinks skipped; copied in 320 s; provenance in `.odoo-src/SOURCE.toml`
- Odoo database: `shop`, recreated 2026-11-06 by `shop db reset` in 87 s (supervisor-approved, to give the integration
  user the "Products / Create" group); 86 modules, no demo data, company and website "Lost Demand Demo Shop", USD,
  generic chart of accounts, en_US, Demo payment provider (test), guest checkout on; integration user
  `shop_integration` with a JSON-2 API key in `.env`; 0 sale orders. **Full catalog (Tasks 2.4a–b, 2026-11-15):
  19,869 products** (all of `products.parquet`), published, no tax, cost = vendor price, one vendor price line each;
  23 public + 23 internal categories under "Shop catalog"; 20 synthetic vendors; **stock**: 18,041 products in stock
  (3–150 units, 18,041 done inventory moves and quants in WH/Stock), 1,828 at 0 (the out-of-stock set); 0 journal
  entries (periodic valuation). Every product: `show_availability=True`, `allow_out_of_stock_order=False`
  (out-of-stock products show "Out of Stock" and cannot be added to a cart; ≤ 5 units show "N Units in stock")
- Snapshots (`local/snapshots/`): **`baseline-catalog`** (2026-11-15, re-saved with `--force` after the
  availability follow-up, 31.9 MB, saved in 12 s: the full catalog
  above — **the baseline every campaign restores**, protocol §8); `before-2-4a` (2026-11-14, 19.8 MB: module
  19.0.0.1.0, no catalog); `baseline-empty` (2026-11-06, 6.9 MB: 1 product, module not installed);
  `after-1-2a-manual-test` (2026-11-06, older: its integration user cannot create products)
- Module `website_sale_lost_demand` **19.0.0.6.0** in `shop` (checked in the database 2026-12-02). Before it,
  19.0.0.5.0 (Task 3.3 branch, upgraded 2026-11-20 after
  `uv run shop env init` added `LOAD_TEST_KEY` to `.env` and `docker compose up -d odoo` recreated the container
  so it reads `LOST_DEMAND_LOAD_TEST_KEY`; then `docker compose restart odoo`). 19.0.0.4.0 (upgraded 2026-11-20 with `odoo module upgrade`, 10 s,
  then `docker compose restart odoo`; 19.0.0.3.0 earlier that day, 19.0.0.2.0 since 2026-11-14). The upgrade logs
  three "Missing not-null constraint on lost_demand.index.queue.*" warnings from its first registry load (code
  ahead of the table); the columns are NOT NULL afterwards and a fresh install logs none. Snapshot `baseline-catalog` still holds
  19.0.0.2.0: after restoring it, upgrade the module again (same catalog data; not re-saved without the supervisor); 19.0.0.1.0 was installed from Apps on 2026-11-06 (browser re-test of 1.3);
  snapshot `baseline-empty` is the state without it. `shop` also holds an archived throwaway user `ld_tester`
  (internal, Website designer) from that test. `shop test module` uses a throwaway `shop_test`, dropped after
  each run
- Elasticsearch: users `odoo_app`, `shop_tools`, personal Kibana user `supervisor` (built-in `editor` role)
- Product index (Tasks 3.1–3.2, 2026-11-20): alias `shop-products` → **`shop-products-v5`** (definition version 2:
  `free_qty`), 19,869 documents (= Odoo's 19,869 products to index: active, `sale_ok`), 1,828 with
  `in_stock=false`; kept in sync by the outbox (empty after the probe run). Old indices `shop-products-v1..v4`
  (~70 MB each; v1–v4 are definition 1) kept — delete them only on the supervisor's instruction. Rebuilds: v1 17 s,
  v2 14 s, v3 21 s (CLI), v4 28 s (Settings button), v5 17 s (CLI). Synonyms set `shop-synonyms`: created empty
  by the first rebuild. The probe runs and the manual test left 64 inventory moves in `shop` on 2026-11-20
  (each stock change undone by a second adjustment); every price and quantity is back to its value
- `.env` has `EVENT_HASH_SECRET` since 2026-12-02 (`shop env init`, Task 4.3); the `odoo` container reads it
  (recreated with `docker compose up -d odoo`); module **19.0.0.8.0** in `shop` (upgraded 2026-12-03 from `feat/cart-events`, no warning: three columns
  `lost_demand_*` on `sale_order`; 19.0.0.7.0 on 2026-12-02)
- `shop-events` holds 11 events after the 4.3 manual test: the 2 samples (`probe`) and 9 `human` events of the
  agent's test browsing (6 searches, 2 clicks, 1 product view; 11 distinct IDs). Real events from now on
- Event stream `shop-events` (Task 4.1, 2026-12-01): definition 1, ILM `shop-events-policy`, pipeline
  `shop-events-ingest`; 2 sample events (`traffic = probe`); Kibana data view "Shop events" imported. Still 2 events
  after the Task 4.2 spike (checked 2026-12-02); its test stream `shop-events-test-spike42-main` was deleted, its
  throwaway containers and volumes (`ldspike`) removed

## Last completed tasks
- 0.1 — Machine inventory (read-only) — confirmed 2026-10-28 (no PR: before the repository existed)
- 0.2 — Version matrix, ADR-001…018, STATUS, glossary — merged 2026-10-28 (PR #1)
- 0.3 — uv, Python 3.12, ENVIRONMENT.md — merged 2026-10-28 (PR #2)
- 0.4 — Repository scaffold, uv project, `shop` CLI skeleton, pre-commit, LGPL-3.0, spec PDF — merged 2026-10-28 (PR #3)
- 0.5 — `shop doctor`, bootstrap scripts, TROUBLESHOOTING.md — merged 2026-10-28 (PR #4)
- 0.6 — CI (`lint`, `tools` on Ubuntu + Windows), `shop lint`, repository settings — merged 2026-10-28 (PR #5)
- PRs #1–#5 were merged by the agent on the supervisor's explicit instruction
- 1.1a — Compose stack, Odoo image, es-setup, `shop env init` — merged 2026-10-29 (PR #8, agent on the supervisor's
  instruction, after CI and SonarCloud were green)
- 1.1b — `shop up/down/status/logs`, doctor `stack`/`elastic`/`kibana`, memory measurement, Kibana limits raised —
  merged 2026-10-29 (PR #9, agent on the supervisor's instruction, after CI and SonarCloud were green)
- 1.4a — `shop odoo-src` (tar stream from the pinned image, stamp, doctor check) — merged 2026-10-29 (PR #11, agent on
  the supervisor's instruction, after CI and SonarCloud were green)
- 1.2a — `shop db create|reset` (Odoo `db init`, `module install`, configure script in `odoo shell`, JSON-2 check),
  `db_name` removed from `odoo.conf` — merged 2026-11-06 (PR #12, agent on the supervisor's instruction after the
  manual test passed and CI and SonarCloud were green)
- 1.2b — `shop snapshot save|restore|list` (pg_dump/pg_restore 16 in the `db` container, filestore tar, checksums,
  restore into a temporary database then swap) — merged 2026-11-06 (PR #13, agent on the supervisor's instruction
  after the manual test passed and CI and SonarCloud were green)
- 1.2a follow-up — integration user gets `product.group_product_manager`; `shop db create` checks create rights on
  `product.template` and `product.supplierinfo` over JSON-2 (`has_access`) — merged 2026-11-06 (PR #14, 85ec82a)
- 1.3 — module skeleton: `services/` (config, ES client with status cache, circuit breaker), read-only Elasticsearch
  status in Website settings, group "Lost Demand / Shop manager", `shop test tools|module [--es]`, doctor `odoo` —
  manual test passed 2026-11-06; squash-merged 2026-11-06 (PR #15, 6da9cab). Browser re-test (2026-11-06, built-in browser): the module was
  not yet in `shop`'s Apps list (the running server had cached "manifest not found"); after `docker compose restart odoo`
  it installed from Apps; status block correct with Elasticsearch up, stopped (Unreachable, page still opens) and
  started again; a non-admin user (throwaway `ld_tester`, archived afterwards) gets Access Error on Settings.
  It found a timeout gap, fixed in PR #15 (supervisor, 2026-11-07): with the `elasticsearch` container stopped,
  resolving its name takes 8 s in the `odoo` container (Docker DNS times out) and the client's `request_timeout`
  does not cover DNS, so a status check took 7.7 s. Every call now runs in a 4-thread pool with a hard deadline
  (`EsClient._within`): the stopped-container check takes 2.09 s (status timeout 2 s), recovery 0.31 s

- 1.4b — merged 2026-11-14 (PR #16, 067b772); manual test passed 2026-11-13 — `docs/setup/PYCHARM.md`, `.run/` (`Odoo (debug)`, `Odoo module tests`, `tools tests`);
  ADR-014 findings. A PyCharm run replaces the `odoo` service container (`docker compose up` + PyCharm's generated
  override; entrypoint kept, 8069 published; `uv run shop up` afterwards); its helper containers use `docker compose
  run` with the entrypoint cleared, and the debug parameters also work that way (`--entrypoint ""` check). Supervisor's
  setup (2026-11-07, PyCharm log): interpreter `Odoo 19 (Docker Compose: odoo)` created 01:19, Python 3.12, helpers
  image 163 MB, also the project interpreter; first Run (not Debug) of `Odoo (debug)` at 01:53 started Odoo in 5 s.
  PyCharm had dropped that interpreter from the `.run/` Odoo configurations (loaded at 00:59, before it existed) and
  turned on "debug just my code": both restored/turned off. Scripted `pdb` check in a throwaway container: breakpoint
  at `res_config_settings.py:60` and step into `orm/environments.py::Environment._` work. Path mappings and the PyCharm
  breakpoint itself not verified yet. First Debug (02:11): no stop, although the compute ran (its Elasticsearch
  calls are in the log): PyCharm maps only `<repo>` ↔ `/opt/project` (`IDE_PROJECT_ROOTS`), the module ran from
  `/mnt/extra-addons`. Fix: both Odoo configurations load it with `--addons-path=/opt/project/addons`. Debug parameters: `--limit-time-real=0` (threaded
  Odoo reloads the server when a paused request passes 120 s, `odoo/service/server.py`, `ThreadedServer.process_limit`),
  `--max-cron-threads=0`

- 1.4b follow-up — merged 2026-11-14 (PR #18, 7661b5f): PyCharm `Odoo module tests` run passed (10 tests, 0 failed, exit code 0). Then
  `shop test module` refused to start ("service odoo is not running and healthy") although `odoo-1` was healthy:
  `parse_ps` kept one container per service and PyCharm's exited `docker compose run` helpers (service `odoo`, label
  `com.docker.compose.oneoff=True`) replaced it. `parse_ps` now skips one-off containers (`shop status`, doctor and
  `shop test module` all use it)

- 1.5 — merged 2026-11-14 (PR #19, 290ccef) — CI jobs `compose` (`shop env init --profile lowmem`, `docker compose config --quiet`) and
  `module` (pull + build, `shop up --no-kibana`, `shop test module --es`; logs printed on failure). Real compose stack,
  not service containers (supervisor, 2026-11-14). Odoo 19 exits non-zero when a test fails
  (`odoo/service/server.py::preload_registries`, `rc += 1`); `shop test module` also checks the summary line.
  Locally: `shop test module --es` 13 tests in 108 s. First CI run failed: BuildKit did not tag the Odoo base image, so
  `shop up` reported it missing (the job now pulls it by name from the Dockerfile); SonarCloud S8541/S8544 on `uv`
  calls (all now `--locked --no-build`). Then green: `module` 3 min 16 s (13 tests in 76 s). Manual test, draft PR #20
  (closed, not merged): a wrong assertion made `module` fail ("1 failed … of 13 tests", `test_healthy_cluster`, run
  43536647116); the revert passed (run 43537104351)
- Doctor fix — merged 2026-11-14 (PR #25, 0e71571): `stack.project_name` honours `COMPOSE_PROJECT_NAME`
  (environment, then `.env`), so the doctor recognises our containers under another project name
- 1.7 — released 2026-11-14 (PR #21 7a95a54, release PR #22 f3926a1, tag `m1-stack`) — regression gate items 1–2 on `develop` 290ccef, 2026-11-14, in an isolated worktree with its own
  `.env` and Compose project `odoo-search-lost-demand-regress` (empty volumes, removed afterwards with `down -v`,
  supervisor-approved; the shop database untouched): clean start healthy in 93 s; license basic; `shop db create` 89 s;
  module install 7 s (19.0.0.1.0); `shop test module --es` 13 passed in 97 s; snapshot restore 38 s. Doctor on the
  regress stack: 3 port FAILs only because the doctor ignores `COMPOSE_PROJECT_NAME`; on the real stack afterwards
  50 OK, 0 WARN, 0 FAIL. Guest checkout not repeated (last checked in 1.2a). `docs/report/notes/M1.md`,
  `docs/progress/CHANGELOG.md`
- 2.1 — merged 2026-11-14 (PR #23, 29c3563); manual test passed (supervisor) — `shop data fetch esci [--dry-run] [--yes]` (`tools/shoptools/data/`): files from the repository's
  Git LFS storage (media.githubusercontent.com) and raw files at the pinned commit, no git clone in `data/`; resumable
  `.part` + Range, size and SHA-256 checked against the pin before the rename; `data/manifest.toml` written atomically
  (sorted, first download date kept). `shop data profile esci` → `results/summary/esci-profile.md` (aggregates only,
  column batches). Doctor section `data` (was a placeholder): size, Parquet markers, LFS pointer detection, manifest;
  WARN before the fetch. New dependency `pyarrow==26.0.0` in a default `data` uv group. detect-secrets flags SHA-256
  values: marked `pragma: allowlist secret` (pins, manifest lines, tests)

- 2.2 — merged 2026-11-14 (PR #24, 5689f1e), tag **`protocol-v1`** (annotated, on 5689f1e): `docs/evaluation/protocol.md`
  approved by the supervisor (decisions D1–D11, all as recommended) after a review that added: dev/test hidden sets
  (thresholds chosen on dev), a negative-control campaign, seed and noisy-shopper robustness runs, a time-to-detection
  curve, a test-typo set, breakdowns incl. a vocabulary-mismatch (synonym) subset, condensed NDCG, effect sizes, Holm
  correction, dev/test duplicate removal, E7 resilience, interview ratings, pre-registration. ADR-013 Accepted.
  Academic supervisor's approval: not needed (supervisor, 2026-12-12; D11)

- 2.3a — merged 2026-11-14 (PR #26, 506ae13, squash, by the agent on the supervisor's instruction after all
  required checks and the SonarCloud gate were green); manual test passed 2026-11-14, run by the agent at the supervisor's request: dry run, two real
  builds with identical output SHA-256 (also equal to `sha256sum` and the manifest; the committed report unchanged),
  and 11 protocol checks recomputed from the raw ESCI file without the builder's code (sizes, splits, texts, dev/test
  disjoint by id and normalized text, qrels = all judgments, gains, catalog = judged products, titles, typo
  coverage), all PASS; 15 random typo rows look plausible. SonarCloud's gate failed on the first push (7 new
  findings: redundant exception, typo-map complexity, composite test assertions); fixed, output hashes unchanged —
  `shop data build-slice [--dry-run]` (`tools/shoptools/data/slice_builder.py`, config `slice.toml`), shared
  `normalize_query` (`normalize.py`, 04 §8.1) and typo model (`typos.py`, protocol §6.3, reused by Locust in M5).
  Seed streams = SHA-256(`<seed>:<label>`) → `random.Random`. Inputs checked against the pinned SHA-256; the manifest
  is deleted first and written last. Fix during the task: pyarrow pre-buffers a whole row group (ESCI files have one),
  1.57 GiB peak; `pre_buffer=False` + 8 MiB buffered stream → 639 MiB, same output hashes. 40 new tests (325 total)

- 2.3b — merged 2026-11-14 (PR #27, 27640d6, squash, by the agent on the supervisor's instruction after all checks
  and the SonarCloud gate were green); annotated tag `protocol-v1.1` on 27640d6 (supervisor's go); manual test passed 2026-11-14, run by the agent at the supervisor's request: dry run, two real
  builds with identical SHA-256 for all 10 outputs (also equal to the build before the SonarCloud fixes; committed
  reports unchanged); 18 random products reviewed: prices, stock and vendor terms plausible, categories right for
  about 13 of 18 (misses from ambiguous bullet-point words: barstools → Beauty, a pillow → Electronics, a jersey →
  Party, a plant pot → Kitchen). SonarCloud's gate failed on the first push (3 findings: a lambda in a loop,
  `dict.fromkeys`, a self-comparing test assertion); fixed, hashes unchanged — step 5 of `shop data build-slice`:
  `enrichment.py` (keyword categories from `categories.toml`, 22 + Other, keyword lists written from dev products
  only, 92.5 % coverage on dev; log-normal prices per category in cents ending .99; log-uniform stock 3–150; vendor
  from a hash of the normalized brand; vendor terms; HTML-free descriptions capped at 2,000 characters),
  `hidden_sets.py` (protocol v1.1 §4, B2: hidden queries stratified by the majority category of their E products,
  largest remainder; hidden-dev excludes dev queries sharing an E product with hidden-test; out-of-stock among E
  products of non-hidden queries), `shop_catalog.py` (tables, statistics, report). Protocol v1.1 written (§4, §10,
  D12, "Changes"), ADR-013 and `04` §3–4 updated. Speed-up during the task: keyword index + cached word folding +
  no HTML parser on plain text, step 23 s → 8 s, same hashes. 41 new tests (366 total). Independent check on the
  real outputs (pyarrow only): 11 rules PASS

- 2.4a — merged 2026-11-14 (PR #28, 53b3958, squash, by the agent on the supervisor's instruction after all checks
  and the SonarCloud gate were green). Manual test passed 2026-11-14, run by the agent at the supervisor's request:
  built-in browser — `/shop?search=windex` (2 results, prices, descriptions), a product page ($36.99, no tax, Add to
  cart, category in the breadcrumb), a category page; backend over JSON-2 — `brand` stored and on the form, 2,000
  published, 0 with a tax, 1,809 with a brand (191 brandless in the source), 2,000 vendor lines, 20 vendors, 23 + 23
  categories; the only other referenced product is Odoo's unpublished "Standard delivery"; re-run 0 created, 0
  updated. No product images (ESCI has none). SonarCloud: gate OK, 4 code smells left for 2.4b — module 19.0.0.2.0 (`brand` on
  `product.template`, on the form after the category; 2 new Odoo tests, `shop test module --es` 15 passed in 164 s);
  `uv run shop import catalog [--limit N] [--dry-run] [--batch-size N]` (`tools/shoptools/catalog_import.py`,
  ADR-019): JSON-2 as the integration user, lookups by `default_code`/`ref`/name with `active_test=False`, only
  missing records created and only differing fields written; `odoo_id_map.parquet`. `json2_call` now has a timeout
  parameter and keeps Odoo's error message; `shop db create` checks create rights on 6 models. Real runs on `shop`:
  200 products in 1.5 s, 2,000 in 16 s (8 ms per product → full catalog ≈ 2.5 min, far under the 30-minute switch
  condition); second runs 0 created, 0 updated; 10 random products match their source rows; `/shop?search=`, a
  product page and a category page answer 200, price shown without tax. Bug found and fixed on the real run: Odoo's
  HTML sanitizer stores `'` and `"` unescaped, so 7 of 200 products were rewritten on every run; quotes are no longer
  escaped and HTML descriptions are compared by their decoded text. 12 new tool tests (378 total)

- 2.4b — merged 2026-11-15 (PR #29, cb00eaa, squash, by the agent on the supervisor's instruction after all checks
  and the SonarCloud gate were green, 0 open findings). Manual test passed 2026-11-15, run by the agent at the
  supervisor's request: built-in browser — "running shoes" 93 results with category filters, the Shoes filter
  (4 pages), a product page with Add to cart; backend over JSON-2 — Nike Air Max 95 price, cost, stock 13 and brand
  equal the source, one done inventory move of 13 into WH/Stock; `shop import verify` 10/10 and 50/50 (seed 7); full
  re-run 35 s with nothing created, updated or adjusted — `shop import catalog` adds cost
  (`standard_price` = vendor price) and stock by a real inventory adjustment per batch (`stock.quant.create` in
  `inventory_mode`, then `action_apply_inventory`; only products whose quantity differs; a conflict answer stops the
  run); `uv run shop import verify [--sample N] [--seed S]` (seeded stream `import-check`, all fields + stock);
  `results/summary/catalog-import.md` per real run (committed: the full import's record); SonarCloud's 4 code smells
  from 2.4a fixed (model-name constants, `product_changes` split); `snapshot.git_sha` made public. Real runs on
  `shop`: the 2,000 existing products updated with cost + stock in 151 s (individual writes: 75 ms per product);
  1,000 new products with stock ≈ 31 ms per product; **full import 442 s** (16,869 created, 15,287 stock
  adjustments, 21.9 ms per product, batch median 5.0 s, max 7.4 s); **second full run 40 s, 0 created, 0 updated,
  0 adjusted**; `shop import verify` 10 of 10 match; counts in Odoo match (18,041 in stock = moves = quants, 1,828 at
  0, cost on all, tax on none, 0 journal entries); snapshot `baseline-catalog` 31.9 MB. 9 new tool tests (387 total)
- 2.4b follow-up — merged 2026-11-15 (PR #30, 6ac56a6, squash, by the agent on the supervisor's instruction after all
  checks and the SonarCloud gate were green, 0 findings). Manual test passed 2026-11-15, run by the agent: built-in
  browser — the out-of-stock Giftgarden shelf is findable in search, its page shows "Out of Stock" and "Get notified
  when back in stock" with Add to cart hidden (the search listing shows no badge: Odoo's sold-out ribbon is not
  configured, possible FR3 work in M3); 19,869 published, all with availability shown and out-of-stock orders refused,
  1,828 at 0; `shop import verify` 20/20 (seed 11); full dry run: nothing to change — importer sets
  `show_availability=True` and `allow_out_of_stock_order=False` (website_sale_stock) on every product; identical
  changes in a batch go out as one `write` (all 19,869 products updated in 122 s instead of one call each); the
  record `results/summary/catalog-import.md` is written only by a run that changed something (it now holds this
  update run; the first full creation is in cb00eaa). Real runs: dry run listed only the two new fields (600-product
  sample), update 122 s, second run 66 s with 0 changes and the record untouched, `shop import verify` 10/10; built-in
  browser: an out-of-stock product shows "Out of Stock" with Add to cart hidden, an in-stock one (13) keeps Add to
  cart, one with 4 units shows "4 Units in stock". `baseline-catalog` re-saved. 3 new tool tests (390 total)
- 2.6 — merged 2026-11-19 (PR #32, 4f62925, squash, after the supervisor's manual test); M2 released the same day:
  release PR #33 (`develop → main`, merge commit 8c7558a), annotated tag `m2-catalog` on it — `baseline_search.py`: the
  5 SonarCloud findings of 2.5 fixed (regex without backtracking, outcome constants, `load_hand_picked` split, plain
  `if` for length buckets); `--no-dev` writes its run folder only and leaves `results/summary/baseline-search.md`
  unchanged. `shop import verify --limit N` draws from the first N products like `import catalog --limit N` (the
  gate found that verify failed 0/10 after a partial import), with a hint when products are missing. 6 new tool
  tests (410 total). Regression gate items 1–3 on 2026-11-19 in an isolated worktree (Compose project
  `odoo-search-lost-demand-regress`, `down -v` afterwards, supervisor-approved; the shop database untouched): clean
  start 387 s (over the 5-minute target; ~17 containers of other projects on the engine, Elasticsearch 2 min 43 s);
  license basic; doctor 48 OK, 5 WARN (disk 37 GB, cluster yellow, ESCI raw files absent in the worktree), 0 FAIL;
  `shop db create` 267 s; module install 8 s (19.0.0.2.0); `shop test module --es` 15 passed in 185 s; snapshot
  save 11 s, restore 113 s then 40 s; `import catalog --limit 500` twice (second: no change); `verify --limit 500`
  10/10. Extra: full import 682 s, second run 38 s with no change, `verify --sample 50` 50/50; `shop eval
  baseline-search` on the clean stack: every table row identical to the committed run. Real stack afterwards:
  healthy in 104 s, doctor 52 OK, 1 WARN (disk), 0 FAIL, 19,869 products published. Details in
  `docs/report/notes/M2.md`
- 2.5 — merged 2026-11-15 (PR #31, d15bebd, squash, by the agent on the supervisor's instruction after all checks
  and the SonarCloud gate were green; 5 code smells left for 2.6). Manual test passed 2026-11-15, run by the agent:
  note and table consistent; built-in browser — "royal blue bedspreads" no result, "royal blue bedspread" 3 results,
  "squritle" shows Odoo's "Showing results for"; re-run of the 20 queries (27 s) identical to the committed rows (the
  `--no-dev` re-run replaced the table, restored by hand; fixed in 2.6) — `uv run shop eval baseline-search
  [--no-dev]` (`tools/shoptools/eval/baseline_search.py`): real `/shop?search=` pages (http mode), result count,
  Odoo's similar-word fallback, page-1 products mapped to ESCI ids; 20 hand-picked queries with controls
  (`docs/report/notes/baseline-queries.toml`, typo / vocabulary / plural / brand / long, dev data only, test queries
  and test-judged products refused by the script) + all 300 dev queries; run folder with `run.json`; generated table
  `results/summary/baseline-search.md`; note `docs/report/notes/baseline-search.md` (how Odoo 19 search works, with
  code references; findings; screenshot list; limits). Published run from a clean checkout at 5bb9e2f (a first run
  on uncommitted code was discarded; the table keeps a "-dirty" mark when that happens). 14 new tool tests (404)

- 3.1 — merged 2026-11-20 (PR #34, squash 7a393ca); manual test passed 2026-11-20, run by the agent: CLI rebuild
  into v3 in 21 s; alias and count checked through the API as `shop_tools` (Kibana sign-in not used); Settings ›
  Website block "In sync" 19,869/19,869 and its "Rebuild product index" button built v4 in 28 s; doctor
  `product index alias` and `product index count` OK. What was built: index definition as
  JSON in the module (`addons/website_sale_lost_demand/elastic/products/`: settings and analyzers of `04` §5,
  strict mapping without `color` — Odoo has no colour field —, empty synonyms seed); `services/product_index.py`
  (pure: definition loader, documents, versioned names, rebuild = synonyms set if missing → `shop-products-v<N+1>`
  → bulk 500 per request → refresh → count must equal both the documents sent and Odoo's count → one `_aliases`
  call; on any failure the alias stays, the half-built index is kept); `models/product_index.py`
  (`lost_demand.product.index`, abstract: reads active `sale_ok` templates in batches of 500, stock from
  `qty_available`, private `_rebuild()` for administrators/superuser); Settings › Website: index status (alias,
  documents vs. products) and "Rebuild product index" button; `uv run shop index rebuild [--check]` (`odoo shell`
  in the container; `--check` = the doctor's count check); doctor: `product index alias` (elastic) and
  `product index count` (odoo, psql count vs. alias count); module 19.0.0.3.0 depends on `website_sale_stock`.
  Synonym sets verified on the basic cluster (empty set accepted; a rule added later applied without reindex),
  recorded in `docs/setup/VERSIONS.md`. Tests: 441 tools (+31), 27 module (+12, 3 of them `es`, on test-only
  `shop-products-test*` indices removed after each test)

- 3.2 — merged 2026-11-20 (PR #35, squash 85102c8, on the supervisor's "merge" after CI). **Manual test passed
  2026-11-20, run by the agent** on the
  supervisor's request ("do the manual test for me"); the Odoo backend sign-in was not used (the agent enters no
  passwords), so backend steps ran through the same server code: (1) product 4242 set to 0 on hand by an
  inventory adjustment over JSON-2 (what "On Hand › Apply" calls) → index `free_qty 0`, `in_stock false` after
  0.63 s; the shop's own availability route `/website_sale/get_combination_info` gave `free_qty 0`, not orderable;
  (2) Settings fields read in `odoo shell` as the admin user: "Reachable", "basic (active)", "In sync" on
  `shop-products-v5` 19,869/19,869, "Up to date"; scheduled action active, every 1 minute; the form view holds
  the new block; (3) Elasticsearch stopped: price saved in 0.11 s, Settings computed in 2.1 s with
  "Unreachable … the shop keeps working" and "1 product changes waiting"; started again: searchable 51.4 s
  later, block back to "Up to date"; (4) probe reproduction (below) and doctor OK; product 4242 restored (price
  35.99, 6 on hand). Screenshots S3.1–S3.3 (`docs/report/kit/figures.md`) still need a signed-in browser.
  Built: outbox
  `lost_demand.index.queue` (template ID as a plain integer, rows written by a pre-commit callback, one per product
  per transaction, then `ir.cron._trigger()`); hooks (all `super()` first): `product.template` and `product.product`
  create/write/unlink (indexed fields only), `product.public.category` write(name)/unlink,
  `stock.quant._update_available_quantity` (the one funnel of inventory adjustments, deliveries, receipts and
  reservations); job *Lost-demand search: sync product changes to Elasticsearch* (every minute + trigger):
  `FOR UPDATE SKIP LOCKED`, merge per product, bulk 500 through the alias with `require_alias=true`, delete
  sent rows, refused items retried after 30 s doubling to 1 h (never dropped; "refused" after 10), outage =
  rows untouched, never raises (Odoo deactivates failing cron jobs), 50 s budget then "partially done";
  index stores the shop's **free quantity** (`free_qty`, website warehouse, `in_stock` also true for products
  without stock tracking) — mapping `_meta.definition_version` 2, the sync waits for a rebuild when the alias
  holds another version; rebuild and sync serialised by a PostgreSQL advisory lock (rebuild locks on its own
  cursor, then reads on a new one: REPEATABLE READ snapshot after the lock), waiting rows due again after a
  rebuild; Settings › Website block "Product changes" (waiting, refused, oldest); doctor `product changes
  waiting` (odoo); `uv run shop probe products [--count 30] [--timeout] [--seed]`; module 19.0.0.4.0.
  Found by tests: the job was first named `_flush`, which overrides the ORM's `BaseModel._flush()` (renamed
  `_send_to_index`). Report kit `docs/report/kit/` created (supervisor's request) and its rule added to
  `CLAUDE.md`. Tests: 462 tools (+21), 45 module (+18, 5 of them `es`)

- 3.3 — merged 2026-11-20 (PR #36, squash b807c00, by the agent on the supervisor's "Merge now" after all six
  checks were green). **Manual test run by the agent 2026-11-20** on
  the supervisor's request (built-in browser for the public shop pages, scripts for the rest; no sign-in):
  (1) "royal blue bedspreads" 1,000 results, a royal blue velvet bedspread first, category bar and price range
  filled; page 2, "price low to high" sort, a category while searching (Bedding & Bath: only bedding hits),
  "theottle cable" (throttle cables first), "windex" (Windex products first): all 200, no error;
  (2) in-stock first: page 1 of three sold-out products' names is all in stock — **finding**: product 35's
  exact name ranks it 1st with `es_tuned` but it is **absent** with the default `es_tuned_stock`: 14,664
  in-stock products loosely match (typo tolerance, any word), the in-stock-first sort fills the 1,000 hits
  before it; also the price sort and page 2 already show weak matches (a $2.99 eyeshadow for "royal blue
  bedspreads"); (3) Elasticsearch stopped: "windex" in the browser shows Odoo's 36 results and its 2
  categories, "theottle cable" Odoo's 0, no error page; started again: Elasticsearch results 97 s later (its
  first answer, 1 s after start, was a 401 while its security index loaded, which re-opened the circuit for
  30 s); while down, one warning per re-opening (every 30 s); doctor afterwards 55 OK, 0 FAIL.
  **Fix (supervisor: "Option A", 2026-11-20):** `es_tuned_stock` asks Elasticsearch for the 1,000 best-scored
  hits (sort `_score`, `template_id`) with `docvalue_fields: ["in_stock"]`, and `hit_ids(in_stock_first=True)`
  puts in-stock ones first within them (stable): the stock rule reorders, never removes. Live re-check: the
  three sold-out exact matches are back (pages 43–45 of 48, after every in-stock hit; page 1 all in stock).
  Tests now 511 tools (+49 in 3.3), 64 module (+19: a sold-out best match shown after the in-stock ones on a
  real page; on the real cluster, with room for one hit the sold-out best match is kept). One module run
  errored on a 14 s page (12 s client timeout) while the supervisor's kind cluster `mlops-lab-*` was busy;
  the re-run passed (same page 0.81 s). Module version unchanged (Python only); Odoo restarted.
  Also found: `shop lint` (pre-commit `--all-files`) checks tracked files only — new files passed unchecked
  until `git add`; fixed in 809df19
  Built: `controllers/main.py` (`WebsiteSaleLostDemand`): `_shop_lookup_products` (website_sale/controllers/
  main.py:239) — Elasticsearch ranks at most 1,000 template IDs (published, website, selected category and its
  subcategories), Odoo re-filters them with `product.template._search_get_detail()`'s base domain as the shopper
  and keeps Elasticsearch's order (or the sort the shopper picked); no text or engine `odoo` → `super()`; any
  `EsUnavailable` / `ConfigError` / `MalformedResponse` → `super()` (native results). `_get_shop_domain`
  (line 158): `super()` without the words AND id in the hits, so categories, attributes and price range follow.
  `services/query_builder.py` (pure, snapshot-tested): `es_plain`, `es_tuned` v0 (untuned: shop analyzers,
  name^3 brand^2 description, `fuzziness AUTO`, `prefix_length 1`), `es_tuned_stock` (in-stock first, rule (a),
  default); ties by `template_id`, `_source: false`, `track_total_hits: false`. `services/shop_search.py`: engine
  switch (`X-Lost-Demand-Key` = `LOAD_TEST_KEY`, `X-Lost-Demand-Engine`; with the key only, response header
  `X-Lost-Demand-Engine-Used`, `odoo_fallback` on failure), one search through `guarded()`. `EsClient`: shopper
  searches on their own 8-thread pool. Config `LOST_DEMAND_ES_SEARCH_MAX_HITS` (1,000, ≤ 10,000) and
  `LOST_DEMAND_LOAD_TEST_KEY` (`.env.example`, compose, optional). Module 19.0.0.5.0. Design review findings
  (category filter pushed to Elasticsearch, price kept Odoo-only, separate pool, `_get_shop_domain`) and the
  test finding (category-page product links) in `docs/report/kit/engineering-log.md`. Tests: 505 tools (+43),
  62 module (+17: 14 `HttpCase` on real `/shop` pages with a fake low-level client — order kept, unpublished
  never shown, pages, category, chosen sort, typo with categories, no-hit, down, circuit, slow within budget,
  switch with/without key —, 3 `es` on the real cluster: stemming, typo, in-stock rule). Live checks
  (agent, 2026-11-20, observations, not recorded runs): `royal blue bedspreads` 0 results with `odoo`, 1,000 with
  the Elasticsearch engines; `theottle cable` 0 → 768, throttle cables on top; warm pages median 246 ms
  (`es_tuned_stock`) vs 453 ms (`odoo`), 18 requests each; Elasticsearch stopped: every page 200 with Odoo's
  results (`odoo_fallback`), ~0.9 s for the first 3, then circuit open (one warning logged) ~0.3 s; started
  again: Elasticsearch results 54 s later

- 3.4 — merged 2026-11-21 (PR #37, squash b68a5cc, by the agent on the supervisor's "Merge now" after all six
  checks were green). **Manual test passed 2026-11-21, run by the agent** on the
  supervisor's request: (1) `uv run shop eval ndcg --engine all --mode both` at 4f5ea13 (440 s): the generated
  table differs from the committed one only in its run line; (2) the table read: run line with a clean commit,
  method notes, "dev only" warning, both modes, comparisons, consistency 300/300; (3) a second run (432 s):
  every table row identical to the first; it had one Elasticsearch fallback in http mode (a single missed
  500 ms deadline, no circuit opening, nothing in the Odoo log), answered by the engine on the retry; (4)
  `--mode direct` alone 34 s with the same numbers; `--set test` and `--engine odoo --mode direct` refused with
  their messages. Improvements from the test: progress lines are flushed at once (a redirected log stayed empty
  until the end), and the run records which (engine, query) needed a retry (`run.json`
  `fallback_retried`, table note). Tests 558 tools.
  Implementation (2026-11-21):
  Built: `tools/shoptools/eval/metrics.py` (NDCG@10 with ESCI gains, judged@10, condensed NDCG@10, percentile
  bootstrap 10,000, paired randomization test 10,000, Holm) and `tools/shoptools/eval/ndcg.py` + `uv run shop eval
  ndcg --set dev --engine <list>|all --mode http|direct|both [--limit N]`: `http` = real `/shop` pages through the
  Task 3.3 evaluation headers (fallback retried once, then the run stops and writes nothing); `direct` =
  Elasticsearch as `shop_tools` with the module's own `query_builder.py` loaded from its file; `both` adds the
  consistency check; dev only (test sets refused until Task 8.2); inputs checked against the slice manifest and
  the protocol's gains; run folder `run.json` (04 §12 fields: git, seed, versions, data SHA-256, shop and index
  state, machine), `rankings.jsonl`, `scores.json`; table `results/summary/ndcg-dev-<mode>.md`. Found and fixed
  during the task (details in `docs/report/kit/engineering-log.md`): the shared page parser skipped product
  links with non-ASCII slugs (12 products, 4 judged for dev queries; found by the consistency check), and the
  Task 2.5 baseline harness had silently measured Elasticsearch since Task 3.3 (no engine header): it now asks
  for engine `odoo` and checks the answer; re-run 2026-11-21 (run `baseline-search-20261121T112213Z`, git
  49e3979): every row identical to the committed table (kept). A first full NDCG run stopped when Docker
  Desktop stopped (nothing written). Tests: 557 tools (+46: metrics 18, harness 22, parser 1, baseline fetcher 5);
  no module change (module stays 19.0.0.5.0)

- 3.5 — merged 2026-11-27 (PR #38, squash 899f714, by the agent on the supervisor's "Merge now" after all six
  checks were green; configuration approved, stock rule (a) kept). Built:
  `TunedConfig` in `services/query_builder.py` (fields, match type, fuzziness, prefix_length, tie_breaker,
  minimum_should_match, name phrase bonus, internal-reference match, stock rule tiered/boosted), `TUNED_V0` kept,
  **`TUNED_V1` = v0 + `tie_breaker` 0.3 + exact case-insensitive `ref` match** is the shop's configuration
  (module 19.0.0.5.0, Python only; Odoo restarted); `tools/shoptools/eval/tuning.py` + `uv run shop eval tune
  <variant> | --list | --table` (variant vs parent in direct mode on dev and a run-time **dev-typo** set, stream
  `dev-typos`; paired difference with halves, hits, in-stock share, took p95, reference@1 on 50 seeded
  products; decision computed by the pre-registered rule); `tuning.toml` (stage 1 committed before any run at
  6d6c3c4, stage 2 at acc8e29, stage 3 at 0e59ad4); `docs/evaluation/experiments.md` (method, rule,
  interpretation, no numbers); ADR-020 (Proposed). **14 experiments of a budget of 15**: kept the tie-breaker
  and the reference match (and their combination `c01`); dropped 9 (typo tolerance off, `cross_fields`, prefix
  0 and 2, "most words must match" — which did cut the weak tail but lost on typo queries —, `most_fields`,
  phrase bonus, lighter description, unstemmed name); stock rule (b) ×1.2 gained clearly but kept 94.99 % in
  stock in the top 10 (threshold 95 %), ×2.0 gained too little: **rule (a) stays** by the rule — the supervisor
  may still choose (b) ×1.2. Fixed during the task: console output crashed on "Δ" in a Windows log (results
  already written; safe output now); the table rounded 94.99 % to 95.0 % (two decimals now); the local demo
  script made runs dirty (now in `.git/info/exclude`, local only). Tests: 603 tools, 65 module (+1 `es`: a
  reference finds its product with v1, not with v0); one module run failed on my own test data (the reference
  shared letters with a test product name) and passed after the fix

- 3.6 — merged 2026-11-28 (PR #39, squash e880c7b, all 6 checks green; ADR-021 Accepted). `lost_demand.synonym` (Website › Configuration › Search synonyms, administrators; validated rules,
  word forms shown as sent; sync by the existing job; 20 editable starting rules; Settings line); module 19.0.0.6.0.
  **Ranking (ADR-021):** a search with a word of an active rule is ranked in tiers over the whole search (typed forms in
  the name, then synonyms, then the rest); other searches keep `TUNED_V1` exactly. The first version (stemmed-word
  bonus, `TUNED_V2`) was removed: "trainers" listed toy trains. `es` test: order for every term of every rule.
  **Found and fixed:** Odoo runs the jobs of every database, so `shop_test` replaced the live synonyms set during module
  tests (product sync of 3.2 had the same hole; all 19,869 live documents compared with Odoo on reference, name and
  published state: no damage; price and stock not compared); `serves_the_shop` guards it. The state row could collide
  between two runs (savepoint). **Corrected:** the starting list is not independent of the dev queries (no test query).
  Direct mode reads the active rules (psql, read-only). Tests: 651 tools, 85 module. Limits: the stock rule still
  comes first, so a sold-out typed match follows in-stock matches of lower tiers; names only; "trainer" is itself
  ambiguous (CPR trainers). Agent note: scratch checks on throwaway indices used the `odoo_app` account of `.env`;
  local branches already squash-merged were deleted (`git branch -D`) when starting 3.4, 3.5 and 3.6

- 3.7 — merged 2026-11-28 (PR #40, squash fc7da99); M3 released the same day (PR #41, 6535414, tag `m3-search`):
  demo script `docs/report/notes/M3-checkpoint.md`, regression gate and note `docs/report/notes/M3.md`, NDCG table
  headers read from the run. Module 19.0.0.6.0; 652 tools tests, 85 module tests. Dev NDCG@10 (shop page,
  `results/summary/ndcg-dev-both.md`, run `ndcg-dev-both-20261128T225048Z`): `es_tuned` 0.5320. The test set has never
  been used

- 4.1 — merged 2026-12-01 (PR #42, squash 733ff0a; branch `feat/event-stream`): `elastic/events/` (ILM policy, ingest pipeline, index template),
  applied by `es-setup`, which creates the stream when missing; roles tightened (read and add only on `shop-events`;
  `shop_tools` may create and delete `shop-events-test-*`); pipeline refuses missing required fields, unknown values
  and `_id` ≠ `event.id` (ADR-009); `uv run shop test events` (also a step of the CI `module` job), `shop events
  sample`, `shop kibana import` (brought forward from 4.5), doctor checks. Found by the live tests: the `fail`
  processor answers 500 (scripts now: 400). Checks: 681 tools tests, 52 event tests, 85 module tests, doctor 57 OK,
  1 WARN, 0 FAIL. Observations, not recorded runs: pipeline 4–13 µs per event (4 × 5,000 events); the Windows and
  Docker clocks differ by about 0.4 s (matters for 4.6). **Manual test passed
  2026-12-01, run by the agent** on the supervisor's request (the supervisor signed in to Kibana): sample sent; both
  sample events shown in Discover, data view "Shop events", no test event; 52 event tests; doctor 57 OK, 1 WARN (free
  disk 21.9 GB, FAIL below 20), 0 FAIL. The second sample was received 0.10 s after its own time (the first 0.44 s
  before): the clock gap is not constant. Not tested: a rollover (needs `elastic`), a clean start
  from empty volumes on this laptop (CI does it)
- 4.2 — [SPIKE] done 2026-12-02 (no module code): options A1, A2, B, C, then D in a second round, measured on a
  copy of `shop` with 0 and 4 workers (delay, added page time, faults, outages, kills, read-only route), and the
  real Elasticsearch stopped for 2 minutes (D5). No option met every limit fixed before measuring; D missed one
  (4 workers, added search time, upper end 10.19 ms against 10 ms). **The supervisor chose D** ("1, choose D"):
  ADR-008 Accepted, `01` §9 updated. Conclusion: `docs/report/notes/spike-4.2-event-pipeline.md` (observations, not
  report figures); spike code `spike/event-pipeline`; raw lines `local/spike42/` (not in git). Checks 2026-12-02 on
  the docs branch: lint passed, 681 tools tests, 52 event tests, 85 module tests (`--es`), compose config, doctor
  58 OK, 0 WARN, 0 FAIL, 1 SKIP

## Latest results
- **Starting synonym list with tiers** (runs `ndcg-dev-direct-20261128T204514Z`, `ndcg-dev-typo-direct-20261128T204555Z`
  against the empty-set runs of 2026-11-27; `results/summary/ndcg-dev-direct.md`, `ndcg-dev-typo-direct.md`): `es_tuned`
  +0.0014 on dev, −0.0002 on dev-typo, neither significant (limit −0.005: kept); http = direct on 300/300 (run
  `ndcg-dev-both-20261128T204653Z`, table not committed); tables regenerated with a correct header in 3.7: dev-typo
  −0.0009, same conclusion. Dev numbers, optimistic
- **Relevance tuning on dev** (`results/summary/tuning-dev.md`, 14 runs `results/tune-*` from clean commits;
  method `docs/evaluation/experiments.md`): see the table; decisions computed by the pre-registered rule
- **NDCG@10 on dev with `TUNED_V1`** (run `ndcg-dev-both-20261127T025204Z`, git a1cb6d6,
  `results/summary/ndcg-dev-both.md`): http `odoo` 0.3247, `es_plain` 0.5001, **`es_tuned` 0.5307**,
  `es_tuned_stock` 0.4661; **`es_tuned` − `es_plain` +0.0306 [+0.0057, +0.0554], Holm p 0.0165** (v0 was not
  significant); both Elasticsearch engines above `odoo` (Holm p 0.0003); direct and http agree 300/300. Dev
  numbers, optimistic for the tuned engine (chosen on them): the reported comparison is Task 8.2. `es_plain`
  moved 0.5000 → 0.5001 since 21 November without a query change (one near-tie at ranks 9–10 flipped:
  segment statistics) — rebuild the index right before the M8 campaign
- **NDCG@10 on the dev queries, all engines, both modes** (run `ndcg-dev-both-20261121T113222Z`, git 49e3979,
  `results/summary/ndcg-dev-both.md`; reproduced by run `ndcg-dev-both-20261121T112458Z`: identical rows,
  identical `scores.json`, rankings identical but for `took_ms`): http mode `odoo` 0.3247, `es_plain` 0.5000,
  `es_tuned` (v0, untuned) 0.5216, `es_tuned_stock` 0.4599; `es_tuned` − `es_plain` +0.0216, interval crosses 0
  (Holm p 0.11: no claim); both Elasticsearch engines above `odoo` (Holm p 0.0003); the stock rule costs about
  0.06 (protocol: a product trade-off, to report); `odoo` shows no result for 73 queries (= the 2.5 baseline);
  direct and http agree on 300/300 top 10s. **Dev only: a tuning baseline for Task 3.5, not a reported result**
- **Product change → searchable in the index (FR1, target < 60 s)** (run `probe-products-20261120T174549Z`,
  commit 55767d6, `results/summary/freshness-products.md`): 30 changes (15 price, 15 stock), **30 visible, 0
  timeouts, p50 1.12 s, p95 2.19 s, max 4.38 s**. Index level only: the shop page searches Elasticsearch from
  Task 3.3. Reproduced in the manual test from clean commit c8641c9 (run `probe-products-20261120T184703Z`,
  not committed as the table): 30/30, p50 1.01 s, p95 1.19 s, max 1.21 s, 0 timeouts. Not a protocol result yet (04 §11.4 is measured again at the M8 campaign). Live outage check
  (agent, 2026-11-20, not a recorded run): with Elasticsearch stopped a price write took 0.06 s and waited in
  the outbox (0 refusals); visible 64.4 s after `docker compose start elasticsearch` (startup + next minute run)
- **Baseline, Odoo's native shop search, dev queries** (run `baseline-search-20261115T022019Z`, commit 5bb9e2f,
  `results/summary/baseline-search.md`): of 300 dev queries, **73 (24 %) show no result** although every wanted
  product is in the shop (15 % for 1–2 words, 23 % for 3–4, 33 % for 5+, 46 % with a negation word); Odoo's
  similar-word fallback changed 2 queries; 188 (63 %) show an exact product on page 1 (optimistic: median 4 results
  in our judged-only catalog). Hand-picked: 17 of 20 find nothing while their controls find the product. Dev data
  only; not a test-set result. **Reproduced 2026-11-19** from a clean stack and a fresh full import (run
  `baseline-search-20261119T154209Z`, git bc36eb3): every table row identical

## Decisions since last milestone
- **Task 4.8 added before M5** (supervisor, 2026-12-11): the professor asked for more customised, more eye-catching
  Kibana dashboards and a page where they all appear together. Supervisor's words: "do it as task 4.8 before M5
  with the optional vega and maximum effort in it. do all the proposed ideas completely". The ideas proposed by the
  agent (2026-12-11), all in scope: (1) an overview dashboard "0 · Overview" with the key panels of the six
  dashboards, in collapsible sections (Kibana ≥ 9.4) per theme: activity, funnel, searches, demand, performance;
  (2) headline metric tiles with trend lines (searches, zero-result share, fallback rate, conversion); (3) one
  colour per event type and per engine across all panels (Lens colour mapping, synced palette); (4) Markdown panels
  (title band, "what this shows", synthetic-categories note); (5) a links panel between the overview and the six
  dashboards (keeps time range and filters); (6) gauges for fallback rate and zero-result share against a target;
  (7) restyle the six existing dashboards to match; (8) a **Vega** chart drawing a real ordered funnel (included);
  (9) a Canvas screen was proposed as optional too — "all the proposed ideas" suggests it is included: confirm in
  the plan. Constraints: free Basic license only, check each feature on the running cluster and record it in
  `docs/setup/VERSIONS.md`; dashboards stay as code in `kibana/dashboards.ndjson` (`uv run shop kibana import`);
  Lens drag-and-drop did not work in the browser pane in Task 4.5, so build saved objects as files and check each in
  Kibana (the supervisor must be signed in to Kibana in the pane). Shipping: no re-release of M4; the work ships
  with the M5 release (tag `m5-shoppers`), with an addendum in `docs/report/notes/M4.md`. Agent's estimate: about 1
  day, plus 0.5–1 day for Vega/Canvas. Screenshots S4.7–S4.12 are taken after 4.8
- **Shop-owner interviews cancelled** (supervisor, 2026-12-11): both interview #1 (Task 1.6) and the pilot demo
  with interview #2 (Task 11.2); no interaction with a real shop is possible. The interviews were the supervisor's
  own addition, not the professor's instruction, so no academic approval is needed. Evaluation item **E6
  "Usefulness"** must be amended to use data from the internet or similar public sources instead (method to
  propose). **Done 2026-12-12** (docs PR `docs/e6-public-sources`): protocol v1.2, decision D13, option C — a
  public-sources study (needs coded from shop owners' public posts under a selection rule fixed before reading,
  a comparison with commercial site-search analytics, a walkthrough on the demo; no ratings); ADR-013 note;
  roadmap Task 1.6 cancelled, Task 11.2 rewritten; `01` open questions 4 (thresholds from data, ADR-010 at M6) and
  7 (closed). The supervisor (2026-12-12): the specification is their own document and the professor supervises
  the project, so no academic approval is needed for v1.1 or v1.2; the report states each departure from the
  specification's wording. Tag `protocol-v1.2` after the merge
- Task 3.6 plan accepted 2026-11-27 ("go as the recommendations", after the supervisor asked for a deeper review
  and a mitigation of over-broad rules): Odoo is the source of truth, the sync job pushes the whole set when it
  differs (no Elasticsearch call on save); no analyzer change, Odoo adds singular/plural forms; a general-
  vocabulary seed list measured on dev before/after (pre-registered: no loss above 0.005 on dev or dev-typo);
  administrators only; **literal-word bonus**: a second scoring of the shopper's own words without synonyms
  (`analyzer: shop_index`), so products matching the typed words rank above synonym-only matches (laptop before
  pc); neutral for queries without synonyms (verified on test resources, to be verified on all dev queries)
- Task 3.5 configuration approved (supervisor, 2026-11-27, "Approve, merge after CI"): `TUNED_V1`, ADR-020
  Accepted
- Task 3.5 stock rule (supervisor, 2026-11-27, "Keep rule (a)"): `es_tuned_stock` keeps rule (a) "tiered"
  (every in-stock product before every sold-out one); rule (b) ×1.2 not chosen (ADR-020)
- Task 3.5 plan accepted 2026-11-27 ("go as the recommendations", after a second, deeper review): query
  settings as data (`TunedConfig`, `TUNED_V0` kept, the winner `TUNED_V1`); `uv run shop eval tune <variant>`
  compares a variant with its parent in direct mode on dev and on a run-time **dev-typo** set (protocol typo
  model, stream `dev-typos`); experiments pre-registered in three stages (single changes on v0, one combination,
  stock rule (b) vs (a)), at most 15 runs; keep/drop computed by the pre-registered rule (+0.005 on dev and no
  loss on either half of dev, or a functional goal met within −0.005); stock rule (a) stays unless (b) gains
  ≥ 0.02 with ≥ 95 % in-stock in the top 10 (supervisor decides); exact internal-reference match if it costs
  nothing
- Task 3.4 plan accepted 2026-11-20 ("go as the recommendations", after a second, deeper review): paired
  statistics (difference interval, randomization test, Holm) included now; `--engine all` adds
  `es_tuned_stock`; an Elasticsearch fallback in `http` mode fails the run (one retry); `--mode both` with the
  consistency check; no test-set path before the freeze (Task 8.2)
- Task 3.3 manual-test finding (supervisor, 2026-11-20, "Option A"): the in-stock rule (a) applies after the
  1,000-hit relevance cut, never before it; Task 3.5 still measures `minimum_should_match` and rule (b)
- Task 3.3 plan accepted 2026-11-20 ("go as the recommendations", after the supervisor asked for a second,
  deeper review): engines `es_plain`, `es_tuned` (v0, untuned) and `es_tuned_stock` (shoppers' default, in-stock
  first by rule (a)); at most 1,000 hits per search; an explicit sort order sorts the hits with Odoo's order;
  Elasticsearch shows published products only, also to internal users
- Task 3.2 plan accepted 2026-11-20 ("go as the recommendations", after a deeper review): index the free
  quantity (definition version 2, rebuild once), the probe measures change → searchable in the index until
  Task 3.3 adds the shop page, refused rows kept and retried hourly (never dropped)
- Report kit (supervisor, 2026-11-20): `docs/report/kit/` is updated at the end of every task (Odoo overrides,
  engineering log, figures, results index, outline); rule in `CLAUDE.md` and the task report template (03 §14)
- Task 3.1 plan accepted 2026-11-19 ("Go, as recommended"): index files inside the module (the Odoo container mounts
  only `addons/`; `elastic/README.md` points there); `shop index rebuild` runs the rebuild in `odoo shell`, no
  administrator rights for the API user; empty synonyms seed until Tasks 3.5/3.6 (chosen on dev queries); no `color`
  field; old indices kept until the supervisor deletes them
- Repository `odoo-search-lost-demand`, public; code license LGPL-3.0-only (`LICENSE` + `COPYING`)
- Repository stays on the Windows drive (consequence in ADR-014: restart Odoo after Python changes)
- Version table approved (ADR-018); PostgreSQL 16 kept; Docker Desktop stays at 4.60.1
- REES46: academic use, attribution, raw data local and never redistributed (ADR-012)
- No global git changes and no `.wslconfig` change (protect other repositories and the other Docker stack)
- Tooling: uv project `shoptools` (uv_build, `module-root = "tools"`), argparse CLI, pre-commit (ruff, pre-commit-hooks,
  detect-secrets), doctor on the standard library only
- GitHub (applied by the agent with `gh`, supervisor-approved): default branch `develop`; ruleset "protect main and
  develop" (PR required, 0 approvals, required checks `lint`, `tools (ubuntu-24.04)`, `tools (windows-2025)`, and
  since 2026-11-14 `compose` and `module` (supervisor), no force-push, no deletion); squash + merge commits, no rebase;
  head branches auto-deleted
- Team: solo developer for now (supervisor, 2026-10-28); the specification lists a co-author who does not open PRs
- No GitHub issues or project board for now
- ADR-008 still Proposed (final after Task 4.2). ADR-013 Accepted 2026-11-14 (protocol v1); ADR-014 Accepted
  2026-11-13 (Task 1.4b)
- Evaluation protocol v1 is binding (`docs/evaluation/protocol.md`, tag `protocol-v1`); `04` §3, §8, §11 point to it.
  Unsatisfied-query signal approved. Seed `20261025` with one derived stream per random step
- Task 2.3 split into 2.3a and 2.3b (supervisor, 2026-11-14)
- Task 2.4 split into 2.4a (brand field, categories, vendors, products with vendor prices, id map) and 2.4b (stock,
  full import, checks, snapshot); importer through the JSON-2 API (ADR-019) unless measured too slow (> 30 min
  projected); imported products carry **no sales tax**, so the shop shows the synthetic prices as they are
  (the generic chart would add 15 %) (supervisor, 2026-11-14)
- Hidden sets: **option B2** (supervisor, 2026-11-14) — protocol v1.1, a deviation from v1 §4 and from the
  specification's "hide 20 % of the catalog". Measured on the slice: hiding single E-targets (v1) empties only 52–71
  of 1,000 queries and ~3 % of hidden products sit in such a query (8,786 of 8,824 E-targets are E for one query;
  median 7 E per query), so recall ≈ 3 % by construction. B2 hides **all** E products of 20 % of each set's queries
  (hidden-test: 140 test queries, ≈ 6.5 % of the catalog; hidden-dev: 60 dev queries, ≈ 2.7 %). The out-of-stock
  set is drawn among E-targets of non-hidden queries. Academic approval: not needed (supervisor, 2026-12-12)
- Personal Kibana user gets the built-in `editor` role (not read-only) because dashboards are built in the UI in
  Task 4.5; `01_ARCHITECTURE.md` §5.2 updated — approved by the supervisor 2026-10-29
- `.odoo-src/` layout `.odoo-src/odoo/...` and translations (`*.po`) excluded by default, `--with-translations` to
  include them (supervisor, 2026-10-29). Copy method: `tar` stream from `docker run --rm --network none`, not
  `docker create` + `docker cp` (no leftover container, exclusion at the source, symlinks skipped on Windows)
- 4.3 — implemented 2026-12-02 on `feat/search-events`, merged 2026-12-02 (PR #44, squash 943fa5d, 6 checks green). Module
  19.0.0.7.0: `services/events.py` (search/click/product_view builders, 04 §8.1 normalization copied from the
  tools with a test that both agree, email/phone masks before the 200-character cap, HMAC session hash of the
  first 42 characters of Odoo's session ID, traffic/run headers only with the load-test key: keyed without a
  traffic header = `eval`), `services/event_sender.py` (bulk `create`, 201/409/400 final, other statuses
  retried, only the error type logged), `models/event_outbox.py` (`lost_demand.event.outbox`, pre-commit write
  in a savepoint with a 200 ms lock timeout, `Waker` thread per process, job every minute + woken, 24 h
  retention as `ir.config_parameter`, `serves_the_shop`), `shop`/`product` overrides and the `product_href`
  template (`sid`, `pos`). Fixed during the task: the job compared PostgreSQL's time with Python's (seconds only)
  and skipped rows of the same second (found by the first module run, 5 failures). Not as planned: the "down,
  then delivered" check against the real cluster runs from the host (`shop test events`, `shop_tools`, test
  stream): `odoo_app` cannot write to test streams; the Odoo tests use a fake stream. Checks: lint passed,
  760 tools tests, 55 event tests, 109 module tests (`--es`), compose config, doctor 56 OK, 2 WARN (free disk
  49.8 GB; module 19.0.0.6.0 in `shop`), 0 FAIL. **CI's first run failed** (lint: detect-secrets on a test
  line; module: 13 shop-search tests): CI's container has the secret, so result links end in `?sid=&pos=`,
  and the tests' link pattern (and the **evaluation page parser** of `baseline_search.py`, used by NDCG's
  page mode) found no product. Locally the container had no secret yet. Both patterns fixed, parser test
  added (e537638); then 6 checks green, 761 tools tests, 109 module tests with the secret loaded.
  **Manual test passed 2026-12-02** (agent, built-in browser + read-only queries as `shop_tools`): result links
  carry `sid` and `pos` (1–21 on page 1, 22–36 on page 2); `search` and `click` share `search.id` and
  session; page 2 and position 24 recorded; an email and phone typed in a search stored as `<email>`,
  `<phone>` (no event holds the raw text); invalid `sid`/`pos` gave a `product_view`; `_id` = `event.id`;
  delays 0.1–0.7 s (one 26 s while the module tests created `shop_test` on the same Odoo); outbox empty.
  Observed: right after Odoo's restart every shop search fell back (`odoo_fallback`): Elasticsearch was cold
  (the shop query took 1,816 ms once, then 66–90 ms); once warm, `es_tuned_stock`, `took_ms` 61 — the known
  "slow return after a restart" issue, not this task. Doctor 57 OK, 1 WARN (free disk 48.4 GB), 0 FAIL
- 4.7 — regression gate 2026-12-04 (items 1–6 and 10, `develop` bb8a99c, isolated worktree and Compose project
  `odoo-search-lost-demand-regress`, empty volumes, `down -v` afterwards; real stack and the 11 `upwilling-*`
  containers stopped meanwhile and restarted after; real volumes untouched): table in `docs/report/notes/M4.md`.
  Passed: license basic; database 191 s, module 19.0.0.8.0 in 17 s; import 500 twice (2nd unchanged), verify 10/10,
  full import 758 s, verify 50/50; index 19,869 in 32 s; search `es_tuned_stock`, fallback with Elasticsearch
  stopped; product freshness 10/10 p95 8.43 s; Kibana import into an empty Kibana, 6 dashboards; event freshness 20/20
  p95 7.54 s; NDCG `es_tuned` 0.5324 vs 0.5320 recorded (others within 0.0002). **Not within target:** clean start
  375 s (300 s), snapshot restore 184 s (60 s); shop back on Elasticsearch 128 s after its restart. Module tests
  130/131 (HTTP read timeout in `test_reordering_a_past_order_logs_its_adds`), 131/131 run again alone. Doctor at the
  end 54 OK, 5 WARN (worktree: no raw ESCI ×3, no `.odoo-src/`; disk 44 GB), 0 FAIL. Real stack after: healthy in
  385 s, doctor 58 OK, 1 WARN (disk), 0 FAIL. Gate log `local/logs/m4-gate-20261204.log` (not in git)
- Wake-up fix (between 4.6 and 4.7) — merged 2026-12-04 (PR #48, squash bb8a99c, 6 checks green), on
  `fix/event-wakeup` (supervisor's "go" 2026-12-04, Odoo restart allowed for a debug log level). Cause shown with
  debug logs: the Docker host's clock steps back 0.5–1.4 s about every 30 s; fix `CLOCK_SLACK_SECONDS = 5` in
  `models/event_outbox.py` (triggers dated 5 s early, rows due up to 5 s ahead). Probe again
  (`probe-events-20261204T165519Z`, git b0535dd): 200/200, p50 0.97 s, p95 1.14 s, max 2.06 s (before: max
  58.11 s, 1 timeout). Deviation from the plan: no "always trigger" and no watchdog (the cause did not need
  them). Checks: lint, tools tests 798 passed, module tests 114/114 and `--es` 131/131 (first `--es` run: 1
  HTTP timeout in `test_a_missing_outbox_table_never_breaks_the_page`, rerun passed). **Manual test passed
  2026-12-04** (agent, at the supervisor's request): `uv run shop probe events --count 50` (run
  `probe-events-20261204T183217Z`): 50/50 found, 0 timeouts, p50 1.03 s, p95 1.17 s, max 1.96 s; 2 clock steps
  back during the run (1.41 s and 0.72 s), within the 5 s slack
- 4.6 — merged 2026-12-04 (PR #47, 31b62ad, squash, 6 checks green, after the manual test).
  `uv run shop probe events [--count 200] [--timeout 30]` (`tools/shoptools/probe_events.py`): real shop
  searches over HTTP, one at a time, load-test key + `X-Lost-Demand-Traffic: probe` + `X-Lost-Demand-Run`, one
  session (cookie), unique letters-only words (`probe` + 12 letters; a test runs them through the module's
  `stored_query`/`normalize_query`); delay = request sent → event found by `_search` on `shop-events` (as
  `shop_tools`), both on the Windows clock; also page time and `@timestamp` → `event.ingested`; 5 warm-ups
  recorded, not counted; stops if an event is not `probe` with this run's ID. **Recorded run**
  `probe-events-20261204T160314Z` (git 19d213a, 200 events, timeout 90 s): `results/summary/freshness-events.md`
  — p50 0.99 s, p95 1.17 s (target < 10 s met), 196 within 10 s, max 58.11 s and 1 timeout (stored 89 s after it
  happened); all 205 events of the run are in the stream (none lost). First run `...T155405Z` (30 s timeout,
  uncommitted code, not citable): 5 of 200 cut off, each stored ~29.5 s after it happened. About 2 % of events
  miss the flush job's wake-up and wait for a later one (ADR-008): **follow-up**. Checks: lint passed, 798 tools
  tests, compose config, doctor 58 OK, 1 WARN (free disk 49.1 GB), 0 FAIL; module tests 130: the first run had 1
  failure (`test_a_wake_up_creates_one_trigger_only`, 2 triggers instead of 1), the second run alone passed
  130/130 (flaky; likely cause in the engineering log, not fixed). Probe events sent: 6 (smoke) + 205 + 205.
  **Manual test passed 2026-12-04** (agent): `uv run shop probe events --count 20` (run
  `probe-events-20261204T161453Z`, 25 events): 19 of 20 in 0.34–2.09 s (p50 0.98 s), event 4 a timeout at 30 s —
  stored 28.7 s after it happened (the known missed wake-up), all 25 in the stream; `git checkout
  results/summary/freshness-events.md` put back the recorded table, tree clean
- 4.5 — merged 2026-12-03 (PR #46, squash a9cd356, 6 checks green); implemented on `feat/kibana-dashboards`.
  `kibana/dashboards.ndjson`: dashboards 1–6 of `04` §10 (ids `shop-dashboard-<n>-<name>`) and the saved Discover
  session `shop-latest-searches`; each dashboard: filter `source: shop and not traffic: (eval or probe)`,
  auto-refresh 5 s, time range 15 min (1) or 7 days (2–6); by-value Lens panels on the data view `shop-events`,
  indexed fields only. Built by the agent in the built-in browser (Kibana 9.5.5, basic): one panel by hand to learn
  the saved format, the others written as saved objects, imported, each dashboard checked in the UI against the
  real events (funnel 3/2/1/1 sessions, zero-result share 12.5 %, fallback rate 75 %), then exported by Kibana.
  Funnel = unique sessions per step in the time range, order not checked. `shop kibana import`: data views first
  (a clean Kibana refused dashboards otherwise), new `--space`. Doctor check `dashboards` (all 6 in Kibana).
  Clean import test: space `import-check` (created by the supervisor) — 1 + 7 objects imported, all 6 dashboards
  render; Kibana gave the objects new ids there (ids are unique across spaces), references followed. Checks:
  lint passed, 783 tools tests, compose config, doctor 58 OK, 1 WARN (free disk 43.6 GB), 0 FAIL; module tests
  skipped (no Odoo change). The temporary format-probe dashboard was deleted (supervisor's OK). **Manual test
  passed 2026-12-03** (agent, built-in browser, guest shop tab next to dashboard 1): 5 searches (`running shoes`,
  `zzqx` — still 1 fuzzy result, `trainers`, `yoga mat`, `qwxzvbnmkjhg` — 0 results), 1 click, add to cart,
  remove from cart; dashboard 1 updated by its 5 s refresh alone (8 events by type, active sessions 1, the 5
  searches with results and engine); 2: funnel 3/2/1/1 → 4/3/2/1 sessions; 3: the 5 queries; 4: zero-result share
  2/13 = 15.4 %, `qwxzvbnmkjhg` listed; 5: new category "Sports & Outdoors" (3 events); 6: fallback 7/13 = 53.8 %.
  Filter check: without the pill the rate became 7/15 = 46.7 % (the 2 probe searches), back to 53.8 % after
  reload (nothing saved). No purchase made. Observed, not this task: `yoga mat` and `windex` record
  `search.result_count` 1,000 (looks like a cap on the count shown); the first search after a while fell back
  (`odoo_fallback`, known cold-start issue). Screenshots S4.7–S4.12 not captured
- 4.4 — merged 2026-12-03 (PR #45, squash 721dfb3, 6 checks green); implemented on `feat/cart-events`. Module
  19.0.0.8.0: `controllers/cart.py` wraps `add_to_cart` (and so `quick_add`), `update_cart`, `clear_cart` and
  `my_orders_reorder` (its own `Cart()` instance bypasses a subclass override): cart quantity per product
  before and after `super()`, rise = `add_to_cart`, fall = `remove_from_cart`, `cart.quantity` = size of the
  change; the session hash, traffic and run ID stored on the order (`sale.order.lost_demand_*`, administrators
  only). `models/sale_order.py`: after `action_confirm()`'s `super()`, shop orders (`website_id`) log one
  `purchase` per product line (no section, note, delivery or down-payment line), `order.id` = `name`,
  `order.line_amount` = `price_total`; an order without a stored session hash logs none. Product facts shared
  by click, cart and purchase events (`product_facts`, `_event_product_facts`). Checks: lint passed, 775 tools
  tests, 55 event tests (`shop test events`), 130 module tests (`--es`, secret loaded; 21 new), compose
  config, doctor 57 OK, 1 WARN (free disk 45.3 GB), 0 FAIL. Two earlier module runs each failed one *other*
  timing test (index sync retry, a search timeout, the 2 s cluster status) while other suites or Docker
  start-up loaded the laptop; the third run, alone, passed 130/130. **Manual test passed 2026-12-03** (agent,
  built-in browser, guest; read-only queries as `shop_tools`): add 2 → `add_to_cart` 2; a second product →
  `add_to_cart` 1; cart line 2 → 1 → `remove_from_cart` 1; no purchase event at the payment step; Demo payment
  "Successful" → order S00005 (3 lines incl. a free delivery line) → exactly 2 `purchase` events, `order.id`
  S00005, `line_amount` 36.99 and 40.99; all 5 events share `session.id` = the order's stored hash, `human`,
  `_id` = `event.id`; delays 0.06–0.11 s (cart) and 1.2 s (purchase); outbox empty. Synthetic guest data
  (example.com). Not captured: screenshots S4.5–S4.6 (checked by queries instead of Discover)
- Odoo image: client set pinned and hash-locked (`--require-hashes`, wheels only, `--no-deps`) after two SonarCloud
  findings on PR #8 (docker:S8541, docker:S8544); `typing-extensions` 4.16.0 shadows Ubuntu's 4.10.0 in `/usr/local`
- SonarCloud runs on PRs (added outside the agent, first seen on PR #8); not a required check. CI `uv` calls use
  `--locked --no-build` (githubactions:S8541/S8544, PR #19)
- CI `module` job runs the real compose stack without Kibana, not service containers (supervisor, 2026-11-14)
- `shop up` never pulls images: missing images stop it with the `docker compose pull` command (no surprise downloads)
- `stop_grace_period`: Elasticsearch 60 s, PostgreSQL 30 s (Elasticsearch was killed with exit 137 at Docker's default 10 s)
- Task 1.2 split into 1.2a (database) and 1.2b (snapshots) (supervisor, 2026-10-29). Company and website "Lost Demand
  Demo Shop", no country (generic chart); integration user with Sales, Inventory and Purchase Administrator rights, no
  Settings rights; persistent (non-expiring) API key, local `.env` only. "Products / Create" added 2026-11-06
  (supervisor): in 19.0 only `product.group_product_manager` creates products, and only Settings implies it
- `db_name` removed from `odoo.conf` (supervisor, 2026-10-29, option A): with it, the 19.0 server creates a blank
  database (admin/admin) at every start (`odoo/cli/server.py::main`). `dbfilter = ^shop$` and `list_db = False` stay;
  scheduled jobs now run on every database owned by `odoo` (only `shop`). The empty auto-created database was dropped
- Kibana memory limit raised (supervisor, 2026-10-29): standard 1536m → 2g, lowmem 1g → 1280m; it idled at 75–88 %
  of the old limits. After the change: 1.34 of 2 GiB at startup (standard)
- Task 1.3 plan accepted by the supervisor's "go" (2026-11-06), with the agent's recommendations: status block in
  Settings > Website (computed, non-stored fields on `res.config.settings`, no new model), manifest license LGPL-3,
  `shop test module` drops and recreates `shop_test` without asking (never the shop database), no `elasticsearch`
  package on the host (the client is imported only when a real client is built), group "Shop manager" created now with
  a header-only `ir.model.access.csv`. Module depends only on `website_sale` for now
- Module services are tested on the host by pytest as the top-level package `services` (`pythonpath` in
  `pyproject.toml`); ruff ignores F401 in addon `__init__.py` and B018 in manifests (Odoo conventions)

## Open issues / risks
- **First shop search after a full import and index rebuild hung 172 s** (M6 gate, 2026-12-16): HTTP 500 at Odoo's
  120 s limit inside `website_sale`'s price-range query, Elasticsearch silent at the same time, server reloaded;
  not reproduced, cause not established. Watch it at the next gate. Clean start 309 s at the same gate (target 300 s).
- **Free disk on C: 26–29 GB** (2026-12-16, down from 37 GB at M5): the doctor's minimum is 20 GB.
- **Every run was marked `git_dirty`** (found 2026-12-15) because of the untracked `docs/report/poster/`. Settled 2026-12-24
  (supervisor): the folder is listed in this laptop's `.git/info/exclude`; the check stays strict (protocol v1.3 §8).
- **Slow clean start and snapshot restore at the M4 gate** (2026-12-04): 375 s (target 300 s) and 184 s (target
  60 s), both slower than at M3; the real stack's restart also took 385 s. Not investigated (likely the machine)
- **Flaky HTTP read timeouts in module tests** (2026-12-04, two different tests, each passing on a rerun)
- **Docker host clock steps back** (found 2026-12-04, wake-up fix): 0.5–1.4 s about every 30 s. The event
  pipeline now tolerates 5 s; other time-based code (Odoo's own triggers, product sync freshness) may see it too,
  not checked. Cause on the host (Docker Desktop / WSL time sync) not investigated (outside the project)
- **Slow return after an Elasticsearch restart (known limit, supervisor's decision: not fixed now).** Demo test of
  2026-11-29: every step the agent ran worked once warm (the backend synonyms step was not part of it). After an
  Elasticsearch restart the shop stayed on fallback for over 180 s once (about 30 s and 70 s in two later runs); the
  first searches after a cold start fell back too. Log: retries missed the 0.5 s deadline while Elasticsearch was
  cold, and each miss reopened the circuit breaker; other containers (`mlops-lab-*`) were running, their effect was
  not tested. No error page
- Snapshot restore took 78 s at the M3 gate (target 60 s): open
- Known search limits (decided): sold-out exact matches come after weaker in-stock ones (stock rule (a)); weak matches
  surface when sorting by price; "trainers" also matches CPR/AED trainers
- Rebuild the index and let the outbox empty before measuring
- Only `ODOO_DB_NAME` may write to the shop's Elasticsearch from scheduled jobs (`serves_the_shop`): Odoo runs the jobs
  of every database it owns. The event sender (4.2/4.3) must keep this guard
- Free disk 21 GiB (about 22.5 GB) on 2026-12-01: enough for M4, not for REES46 in M7 (13.7 GB plus the events). Docker has 12.5 GB of memory
  (8.3 GB before); `odoo:19.0-20261015` is on the machine again (our image was built from nothing at the M3 gate)
- PyCharm Pro trial ends 2026-11-14. Supervisor decision (2026-11-13): apply for the free JetBrains educational (student)
  license, which keeps the Docker Compose interpreter; free, verified by university email, ISIC/ITIC card or GitHub
  Student Pack, valid one year and renewable while a student (JetBrains sales FAQ). Applying is human-only. Until it is
  active, PyCharm's free tier cannot debug in Docker: use the scripted `pdb` check or wait; the host-run fallback
  (`docs/setup/PYCHARM.md` §9) stays the plan only if the license is refused
- Docker memory 8.3 GB is at the low edge of `standard` and shared with another project's containers
- XML-RPC/JSON-RPC: deprecated in Odoo 19, removal planned in Odoo 22 (`.odoo-src/odoo/addons/rpc/controllers/__init__.py`);
  the tools use JSON-2 only (`POST /json/2/<model>/<method>`, bearer API key)
- Free disk: 72 GB on 2026-11-14 after the supervisor freed space (2.2 GB that morning: doctor FAIL; 37.5 GB on
  2026-11-06). Docker images 18.9 GB (14.7 GB unused, mostly other projects). Datasets (ESCI 1.1 GB, REES46 13.7 GB)
  come in M2/M7. Never prune without the supervisor
- The supervisor's kind cluster (`mlops-lab-*`, `kind-registry`, another project) restarts with Docker Desktop; the agent
  stopped it on request (2026-11-14, and again 2026-12-04 when the PC froze: about 2 GB, 50–60 % CPU), never
  removed. Start again: `docker start kind-registry mlops-lab-control-plane mlops-lab-worker mlops-lab-worker2`
- `shop test module` takes about 85–90 s (fresh `shop_test` with `website_sale` and its dependencies) and runs a second
  Odoo process in the `odoo` container next to the development server
- Kibana and Elasticsearch memory under real dashboard and indexing load is not measured yet (M4, M7, M8)
- Clean start 387 s on 2026-11-19 (target < 5 min; 93 s on 2026-11-14) with ~17 containers of other projects running
  (a kind cluster among them); the timing targets assume a quieter engine. Stop other stacks before timed runs
- Fresh stack: cluster health was yellow at the M2 gate. Checked 2026-11-20: Kibana 9.5 creates
  `.entity_analytics.watchlists.default` with `auto_expand_replicas: 0-1`, so on one node it settles at 0 replicas
  (green on the real stack). The yellow was most likely transient while Kibana started; `es-setup` cannot change an
  index created after it runs, so nothing was changed. Re-check at the M3 regression gate
- Free disk 39.2 GB on 2026-11-20 (35.7 GB on 2026-11-19; doctor WARN below 50 GB): enough for M3; never prune
  without the supervisor
- The PostgreSQL password was shown once in the agent chat (process list check, before the fix); it never reached
  the repository. Rotate it if the transcript is shared (needs `ALTER USER` on the existing volume)

## Waiting on human / supervisor
- Approve the detection thresholds at the freeze (Task 8.1), from campaign D1 (Task 8.0g), by the rule of protocol v1.3 §5.3
- After the ERP exam (2026-12-26): rotate `LOAD_TEST_KEY` in `.env` and restart Odoo; confirm deleting `film/state.json`,
  `film/out` and `film/frames` (next to the repository)
- Screenshots S3.1–S3.14 not done
- Calendar of milestone dates in `docs/ai/05_ROADMAP.md` (optional, helps warn about delays)
- Screenshots S4.1–S4.16 (`docs/report/kit/figures.md`); S4.7–S4.16 after the Task 4.8 manual test
- Task 4.8 clean import test (optional): create an empty space `import-check` (Kibana › Stack Management ›
  Spaces), then the agent runs `uv run shop kibana import --space import-check` and checks it; delete the space after
- Optional: compact Docker Desktop's disk file (`docker_data.vhdx`, 71.2 GB for about 44 GB of content on
  2026-12-04; steps given in the chat that day: snapshot first, quit Docker, `wsl --shutdown`, diskpart
  `compact vdisk`). The supervisor runs it; the agent then checks the stack (`shop up`, `shop doctor`)

## Next step (exact)
- **Working mode (supervisor, 2026-12-24; replaces the "15 % budget, lean mode" note):** work normally, with the usual
  checks. Shorten, split or parallelise any run over 1 hour without making it unreliable, and say what was reduced; if
  the protocol requires the long version, ask first.
- **Supervisor, 2026-12-24:** finish M8 and M9 now, and keep what the demo, the report and the presentation need. So: all work runs on
  the campaign stack; the demo database and events, `main.pdf`, `images/stills/` and the film files stay untouched; no key
  rotation before the exam (Saturday 2026-12-26). For the demo: check out ea22b94, then `uv run shop up` without `COMPOSE_PROJECT_NAME`.
- **Next task (after the ERP exam): 8.3, campaigns D2 and D4–D6**, then 8.2, 8.4, 8.5 and the scope review (8.6).
- Never delete `docs/report/latex/main.pdf` and `images/stills/`: git-ignored, only on this laptop.
- Run the scenario from the repository folder `odoo-search-lost-demand` (from its parent folder `uv` finds no `shop`).
- Agent note: run `shop lint` as the very last step before committing, after the docs and the report kit
  (PR #60's first CI lint failed on a doc edited after the local lint run).
- M6 released 2026-12-17 (tag `m6-loop` → 2525012); M5 released 2026-12-16 (tag `m5-shoppers` → aea610b).
- Screenshots S5.1–S5.4 (`docs/report/kit/figures.md`), any time.
- PR #56 merged 2026-12-16 (b7bc541); Task 5.3 merged (PR #55, 019334e). The 12 paid but `draft` orders of the first
  reproduction were confirmed by Odoo's payment cron (54 of 54 `sale`).
- E6 amendment done: PR #52 squash 6088ce2 on `develop`, annotated tag `protocol-v1.2` (→ 6088ce2) pushed
  2026-12-15. Screenshots S4.7–S4.17 can be taken any time.
- `docs/report/poster/` (`m4-poster.html`, `recap-poster.html`, `HOW-TO-DISPLAY.md`) stays untracked on purpose:
  never commit it unless the supervisor asks.
- Task 4.4, not covered by tests or accepted as limits (to confirm): a purchase has the session of the cart's last change; cart lines Odoo
  changes by itself (cart page clean-up, abandoned-cart revival, login merge) are no events; purchase events
  carry no quantity (the schema has none for them). Task 4.3 accepted (supervisor, 2026-12-02): a forged `sid` makes a fake click; `session.id` changes at
  login/logout; each search page viewed is its own `search` event; a keyed request without a traffic header is
  `eval`. Follow-ups noted: no "events waiting" line yet on the settings page or in the doctor; bots and
  crawlers count as `human`; screenshots S4.3–S4.4 not captured (checked by queries instead of Discover)
- Known from 4.2: with both job workers busy, events wait up to about 40 s; the added page time with 4 workers is
  not proven under 10 ms (ADR-008, revisit)
- Task 3.4's manual-test steps, for reference: (1) `uv run shop eval ndcg --engine all --mode both` (about 7 min; the stack up,
  Kibana not needed); (2) open `results/summary/ndcg-dev-both.md`; (3) run it again and compare the table rows
  (`git diff results/summary/ndcg-dev-both.md` shows only the run line); optional: `--mode direct` alone
  (under a minute), `--set test` (refused)
- Task 3.5 must address what remains of the 3.3 finding: sold-out exact matches sit after up to ~1,000 weak in-stock matches
  (`minimum_should_match`, rule (b) "boosted"), and weak matches surface under the price sort. The original manual-test steps, kept for the supervisor's own run (the stack
  runs module 19.0.0.5.0 with the fix):
  1. Browser, `http://127.0.0.1:8069/shop?search=royal blue bedspreads` (Odoo alone finds nothing: baseline),
     `theottle cable` (typo), `windex`: results, prices, pages; open page 2; pick "Price - Low to High" in the
     sort menu; open a category from the left list while searching;
  2. a sold-out product of the results sits after the in-stock ones (e.g. search a word of the Giftgarden shelf
     from the 2.4b follow-up);
  3. `docker compose stop elasticsearch`, search again: results (Odoo's own, e.g. `royal blue bedspreads` shows
     none, `windex` 36), no error page; `docker compose start elasticsearch`: within ~1–2 min Elasticsearch
     results return (breaker cooldown 30 s after Elasticsearch answers again);
  4. optional: `uv run shop doctor`; read `docs/report/kit/odoo-overrides.md` § Task 3.3;
  5. say "merge" (or what to change). Screenshots S3.7–S3.9 (`docs/report/kit/figures.md`) need a browser.
- Known limits to decide later (not bugs of 3.3): the sort menu still says "Featured" while results are in
  relevance order (a "Relevance" entry would be a template change); the Elasticsearch engines do not search the
  internal reference (`default_code`), Odoo's does — a Task 3.5 candidate; typo tolerance makes totals large
  (capped at 1,000) — `minimum_should_match` is a Task 3.5 experiment; the first search after a restart of
  Elasticsearch can fall back once (cold caches, 518 ms measured)
- Task 3.2's optional screenshots S3.1–S3.3 and its manual-test steps, for reference:
  1. Odoo › Inventory › a product › "On Hand" › set the quantity to 0 (or Settings › Website, change a price);
     within a minute `GET shop-products/_search?q=template_id:<id>` (Kibana Dev Tools, read-only) shows
     `free_qty: 0`, `in_stock: false` (shop ordering by stock comes with Task 3.3);
  2. Settings › Website › "Product changes": "Up to date"; Settings › Technical › Scheduled Actions shows
     "Lost-demand search: sync product changes to Elasticsearch" (every 1 minute);
  3. `docker compose stop elasticsearch`, change a price: the save is instant and the block shows "1 product
     changes waiting"; `docker compose start elasticsearch`: within ~1–2 min it is sent (block back to "Up to date");
  4. `uv run shop probe products` → read p50/p95 (last run: p95 2.19 s), then `uv run shop doctor`
     (`product changes waiting` OK);
  5. read `docs/report/kit/odoo-overrides.md` (the file asked for the report)
- Supervisor: old product indices (`shop-products-v1..v3`, ~70 MB each) are kept; say when to delete them
- Idea for M4/M6 (not decided): Odoo's "Get notified when back in stock" form on out-of-stock pages is an explicit
  lost-demand signal (a shopper asking for a missing product); consider it as an extra event
- Agent note: `odoo module upgrade -c /etc/odoo/odoo.conf -d shop website_sale_lost_demand` inside the `odoo`
  container (`MSYS_NO_PATHCONV=1` in Git Bash), then `docker compose restart odoo`, upgrades the module in `shop`
- Follow-up (before M9 facets, optional): keyword categories are right for roughly 3 of 4 products; ambiguous
  bullet-point words cause most misses. Tuning them (dev products only) changes the catalog hashes and the hidden
  sets' strata: rebuild the slice, re-run the import and re-save `baseline-catalog`, all before any campaign
- Supervisor: academic supervisor's approval of protocol v1.1 if required (D11)
- Observation for 2.3b/M5 (not a protocol deviation): the typo position is uniform over the word's letters, so
  first-letter typos ("poll" → "opll") occur; real typos are rarer there. The shopper model may weight positions
- Supervisor: JetBrains student license; optional PyCharm screenshots 01–05 and 08 (`docs/setup/PYCHARM.md` §7); the
  screenshots listed in `docs/report/notes/M1.md` (Task 1.6 interview cancelled 2026-12-11)
- Agent note: PyCharm rewrites `.run/*.run.xml` from its in-memory copy and can undo committed changes (it dropped
  `--addons-path` and turned "debug just my code" on again on 2026-11-13): check `git diff .run` before committing
- Agent note: Odoo `call_kw` takes the record ids as the first argument of non-`@api.model` methods
  (`odoo/service/model.py`): `onchange` over `/web/dataset/call_kw` needs `args = [[], values, names, spec]`
- Agent note: on Windows, `python3` in Git Bash is the Store stub and hangs; use `uv run python`
- Agent note: SHA-256 values and 40-hex commits trip detect-secrets: mark them `# pragma: allowlist secret`
  (pins, manifest lines, tests) or use non-hex test values
- Agent note: never poll CI (no `gh pr checks --watch`, no sleep loops); auto-merge is off in the repository: ask the
  supervisor to come back when a run has finished. Required checks: lint, tools ×2, compose, module (~3–4 min)
- Agent note: to work on a second branch while the checkout is busy (a long download, PyCharm open), use a git
  worktree next to the repository and remove it after the merge; never switch branches under a running job
- Agent note: a stack run under another Compose project (isolated regression) needs `COMPOSE_PROJECT_NAME` set for
  every command of that run only; the doctor honours it since PR #25
- Agent note: a new module needs `docker compose restart odoo` before Apps > Update Apps List: 19.0 caches manifest
  lookups per process, including "not found" (`odoo/modules/module.py`, `Manifest._get_manifest_from_addons`)
- Agent note: in the built-in browser, navigating to the same Odoo URL (only `#...` differs) does not reload the page;
  go to another URL first. `Update Apps List` needs `?debug=1`
- Agent notes: detect-secrets flags `*_PASSWORD = "..."` and multi-key strings in tests — build test `.env` text from a
  dict, mark fake values with `# pragma: allowlist secret`; never print container command lines or `.env` values
- Agent note: `shop lint` (`pre-commit run --all-files`) skips untracked files and no git hook is installed:
  `git add` new files before running lint (PR #11 failed CI `lint` on two new files that passed locally)
- Agent note: `docker compose exec` forwards stdin; every Docker call without input now uses `stdin=DEVNULL` (it
  swallowed the `shop db reset` confirmation). The agent's background commands get no stdin: feed a prompt from a file
  in a foreground command
- Agent note: in Git Bash, `/etc/...` arguments to `docker compose exec` are rewritten to Windows paths; prefix
  one-off commands with `MSYS_NO_PATHCONV=1` (the `shop` tools call Docker from Python and are not affected)
