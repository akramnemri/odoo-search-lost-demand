"""Virtual shoppers (FR11, Task 5.1): search and click, driven by the model in `shoptools/shoppers.py`.

One Locust user = one shopper. Each task is one visit with a fresh Odoo session (cookies cleared): pick a
query from the traffic pool, maybe type it with a typo, search, click results by their labels; after zero
results, leave or try another query. Cart and checkout come in Task 5.2.

Every request carries the load-test key, `traffic: virtual` and the run ID (docs/ai/02_CODING_STANDARDS.md
§6), so the module tags its events `traffic=virtual` with `labels.run_id`. Run ID: `LOST_DEMAND_RUN_ID`, or
`locust-<UTC time>` when unset.

Run it from WSL (loadtest/README.md): `locust -f loadtest/locustfile.py`, then open http://localhost:8089.
"""

from __future__ import annotations

import itertools
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from locust import HttpUser, task

from shoptools import shoppers, stack
from shoptools.envfile import parse_env
from shoptools.eval.baseline_search import BaselineError, parse_shop_page

REPO_ROOT = Path(__file__).resolve().parents[1]

# The module's evaluation headers (services/shop_search.py, services/events.py), honoured only with the key.
KEY_HEADER = "X-Lost-Demand-Key"
TRAFFIC_HEADER = "X-Lost-Demand-Traffic"
RUN_HEADER = "X-Lost-Demand-Run"
PRODUCT_PAGE_MARKER = 'id="product_detail"'


def _load_test_key() -> str:
    env_file = REPO_ROOT / ".env"
    key = (
        parse_env(env_file.read_text(encoding="utf-8")).get("LOAD_TEST_KEY", "") if env_file.is_file() else ""
    )
    if not key:
        raise SystemExit(
            ".env has no LOAD_TEST_KEY: run `uv run shop env init`, then `docker compose up -d odoo`"
        )
    return key


MODEL = shoppers.read_model(REPO_ROOT)
POOL, LABELS = shoppers.read_traffic_pool(REPO_ROOT)
SAMPLER = shoppers.QuerySampler(POOL, MODEL.zipf_s, MODEL.seed)
RUN_ID = os.environ.get("LOST_DEMAND_RUN_ID") or datetime.now(UTC).strftime("locust-%Y%m%dT%H%M%SZ")
HEADERS = {KEY_HEADER: _load_test_key(), TRAFFIC_HEADER: "virtual", RUN_HEADER: RUN_ID}
_SHOPPER_NUMBERS = itertools.count(1)


class Shopper(HttpUser):
    host = stack.ODOO_URL.replace("127.0.0.1", "localhost")

    def on_start(self) -> None:
        self.number = next(_SHOPPER_NUMBERS)
        self.rng = shoppers.shopper_rng(MODEL.seed, RUN_ID, self.number)

    def wait_time(self) -> float:  # between two visits
        return shoppers.think_time(MODEL, self.rng)

    def _pause(self) -> None:
        time.sleep(
            shoppers.think_time(MODEL, self.rng)
        )  # gevent-patched by Locust: other shoppers keep running

    @task
    def visit(self) -> None:
        self.client.cookies.clear()  # a new visit is a new Odoo session
        for attempt in range(MODEL.max_searches):
            if attempt:
                self._pause()
            query = SAMPLER.draw(self.rng)
            page = self._search(shoppers.typed_text(query, MODEL, self.rng))
            if page is None:
                return
            links = shoppers.parse_result_links(page)
            if links:
                for link in shoppers.choose_clicks(links, LABELS.get(query.query_id, {}), MODEL, self.rng):
                    self._pause()
                    self._open_product(link)
                return
            if not shoppers.retries_after_zero_results(MODEL, self.rng):
                return

    def _search(self, text: str) -> str | None:
        with self.client.get(
            "/shop", params={"search": text}, headers=HEADERS, name="/shop?search=[q]", catch_response=True
        ) as response:
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")
                return None
            try:
                parse_shop_page(response.text)  # a 200 error page is a failure (02 §6)
            except BaselineError as error:
                response.failure(str(error))
                return None
            response.success()
            return response.text

    def _open_product(self, link: shoppers.ResultLink) -> None:
        with self.client.get(
            link.url, headers=HEADERS, name="/shop/[product]?sid=[sid]&pos=[pos]", catch_response=True
        ) as response:
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")
            elif PRODUCT_PAGE_MARKER not in response.text:
                response.failure("not a product page")
            else:
                response.success()
