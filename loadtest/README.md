# Virtual shoppers (Locust, FR11)

Shoppers replay real ESCI queries against the shop (Milestone 5). Task 5.1: search and click; cart and checkout
come in Task 5.2, run profiles and reports in Task 5.3.

| File | What it is |
|---|---|
| `shopper_model.toml` | The model's settings (`docs/ai/04_DATA_SEARCH_EVALUATION.md` §9): seed, Zipf popularity, typo rate, zero-result retry, click attractiveness by label, think time |
| `locustfile.py` | One Locust user class: one visit = a fresh Odoo session, searches, clicks |
| `../tools/shoptools/shoppers.py` | The decisions (query choice, typos, clicks), tested in `tools/tests/test_shoppers.py` without Locust |

Every request sends the load-test key (`LOAD_TEST_KEY` of `.env`), `X-Lost-Demand-Traffic: virtual` and the run
ID (`LOST_DEMAND_RUN_ID`, or `locust-<UTC time>`), so the events are tagged `traffic: virtual` with `labels.run_id`.
It is a simulation: reported as a threat to validity (`docs/evaluation/protocol.md` §10).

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

Headless, for example 2 users for 90 s:

```bash
LOST_DEMAND_RUN_ID="smoke-$(date -u +%Y%m%dT%H%M%SZ)" \
  uv run --group load locust -f loadtest/locustfile.py --headless -u 2 -r 1 -t 90s --only-summary
```

The stack must be up (`uv run shop up` on Windows) and `data/processed/` built (`uv run shop data build-slice`).
