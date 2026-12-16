# Virtual shoppers (Locust, FR11)

Shoppers replay real ESCI queries against the shop (Milestone 5): search and click (Task 5.1), add to cart and
guest checkout with the demo payment provider (Task 5.2); run profiles and reports (Task 5.3).

| File | What it is |
|---|---|
| `shopper_model.toml` | The model's settings (`docs/ai/04_DATA_SEARCH_EVALUATION.md` §9): seed, Zipf popularity, typo rate, zero-result retry, click attractiveness by label, think time |
| `profiles.toml` | Run profiles (`smoke` 5 shoppers 2 min, `load` 50 shoppers 10 min; `detection` and `speed` in M8) and the WSL settings |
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
failed. These are informal readings: the reported speed measurement (E3) is the `speed` profile of M8.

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
