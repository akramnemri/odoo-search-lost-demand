# Virtual shoppers (Locust, FR11)

Shoppers replay real ESCI queries against the shop (Milestone 5): search and click (Task 5.1), add to cart and
guest checkout with the demo payment provider (Task 5.2); run profiles and reports (Task 5.3).

| File | What it is |
|---|---|
| `shopper_model.toml` | The model's settings (`docs/ai/04_DATA_SEARCH_EVALUATION.md` §9): seed, Zipf popularity, typo rate, zero-result retry, click attractiveness by label, think time; variants (`noisy`) |
| `profiles.toml` | Run profiles (informal: `smoke` 5 shoppers 2 min, `load` 50 shoppers 10 min; campaigns: `detection`, `detection-short`, `detection-noisy`, `speed`) and the WSL settings |
| `locustfile.py` | One Locust user class: one visit = a fresh Odoo session, searches, clicks, cart, checkout (the routes are listed in its docstring) |
| `../tools/shoptools/shoppers.py` | The decisions (query choice, typos, clicks), tested in `tools/tests/test_shoppers.py` without Locust |

Every request sends the load-test key (`LOAD_TEST_KEY` of `.env`), `X-Lost-Demand-Traffic: virtual` and the run
ID (`LOST_DEMAND_RUN_ID`, or `locust-<UTC time>`), so the events are tagged `traffic: virtual` with `labels.run_id`.
It is a simulation: reported as a threat to validity (`docs/evaluation/protocol.md` §10).

Checkouts create real records in the dev database: a synthetic guest contact (`Virtual shopper N`,
`…@example.com`), a confirmed order, a payment transaction and a delivery order, and they reserve stock. Visits
that add to the cart without paying leave draft orders. A baseline snapshot is restored before every measured
campaign (protocol §5.3).

## Run it (from WSL)

Locust runs in WSL (Ubuntu), not on Windows (supervisor's choice, 2026-12-15): gevent is at home on Linux, and WSL
reaches the shop at `http://localhost:8069`. The WSL environment lives in the Linux home folder, so it never touches
the Windows `.venv` of the repository.

```bash
cd "/mnt/c/Users/MSI/Desktop/1info/Lost Demand (ERP+ Big Data)/odoo-search-lost-demand"
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/odoo-search-lost-demand" UV_LINK_MODE=copy
uv sync --frozen --group load          # once, and after a dependency change
uv run --group load locust -f loadtest/locustfile.py
```

Then open http://localhost:8089 in a Windows browser, set 2 users, and start. Kibana › "1 · Live activity" shows
the searches and clicks within seconds (traffic `virtual`).

## Profile runs (from Windows)

```powershell
uv run shop shoppers run --profile smoke
uv run shop shoppers run --profile load
```

The command runs on Windows and starts Locust in WSL by itself (`wsl.exe --exec`, no WSL terminal needed). It
writes `results/shoppers-<profile>-<UTC time>/` (git-ignored): Locust's CSV statistics, `report.html`,
`stats.json`, `locust.log`, and `run.json` (commit, profile, shopper model, seed, versions, data checksums,
machine). It prints the count, error rate, p50 and p95 per request, the search page first, and fails if a request
failed. The speeds of these profiles are informal readings: the reported measurement (E3) is the `speed` profile.

`run.json` also records how the shop is set up (`shop_setup`: Odoo workers, background order e-mails, memory limits),
and `requests.csv` holds one row per request (start in seconds since the start of the test, response time, failed or not).

## Campaign runs (M8, protocol v1.3)

| Campaign | Command | Length |
|---|---|---|
| D1, D2, D3 | `uv run shop shoppers run --profile detection` | 45 min |
| D4, D5 | `uv run shop shoppers run --profile detection-short --traffic traffic-2` (then `traffic-3`) | 20 min |
| D6 | `uv run shop shoppers run --profile detection-noisy` | 20 min |
| E3, three repetitions | `uv run shop shoppers run --profile speed --traffic traffic-1` (then `traffic-2`, `traffic-3`) | 2 + 10 min |

A traffic stream (`traffic-1`…) fixes the shoppers' choices: two runs with the same stream have the same shoppers. What
is hidden, the baseline and the job are the campaign's own steps, not the profile's. A campaign run on a working copy
with changes prints a warning: it cannot be reported.

The steps around a detection run (Task 8.0c; `hide` changes the shop database, never use it on the demo database):

```powershell
uv run shop eval hide --set hidden-dev --apply
uv run shop shoppers run --profile detection
uv run shop eval detection --run <run ID> --set hidden-dev
uv run shop eval hide --revert
```

D2 has nothing to hide and is scored with `--set none`; D3 to D6 use `hidden-test`, D3 with `--control <run ID of D2>`.
Both need the freeze tag. Score before the next run or a restore: the stock is read at the first scoring. The table goes
to `results/summary/`; commit it before the next campaign, or that run is marked as made on a changed working copy.

The `speed` profile needs 4 Odoo workers and background order e-mails, and refuses to start otherwise:

```powershell
docker compose -f compose.yaml -f compose.loadtest.yaml up -d --wait odoo
uv run shop shoppers run --profile speed --traffic traffic-1
uv run shop up
```

The last command puts the development server back. The reported figures (`measured` in `run.json`) are the requests started
in the 10 minutes after the warm-up. `report.html` and Locust's CSV files cover the whole run.

The stack must be up (`uv run shop up` on Windows) and `data/processed/` built (`uv run shop data build-slice`).

## Watching the database during a run

```powershell
uv run shop shoppers watch-db --seconds 760
```

Start it in a second terminal just before a profile run. Every 2 s it records what Odoo's database sessions are
doing and waiting on (SQL with every value replaced by `?`), and asks the Odoo workers for their Python stacks
(written to the Odoo log) when a transaction passes 45 s or the shop stops answering. It writes
`results/pgwatch-<UTC time>/` (`samples.jsonl`, `summary.txt`, `run.json`) and prints the summary and the
`docker compose logs` command for the same period. Written for the 4-worker stall of 2026-12-16
(`docs/report/kit/engineering-log.md`).
