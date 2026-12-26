"""Virtual shoppers (FR11, Tasks 5.1-5.2), driven by the model in `shoptools/shoppers.py`.

One Locust user = one shopper. Each task is one visit with a fresh Odoo session (cookies cleared): pick a
query from the traffic pool, maybe type it with a typo, search, click results by their labels; after zero
results, leave or try another query. After a click, maybe add the product to the cart; a visit that ends with
a cart may check out as a guest, paying with the demo provider.

The checkout makes the same requests as the browser (Odoo 19.0 source, read for Task 5.2):
`/shop/cart/add` (website_sale/controllers/cart.py `add_to_cart`, JSON-RPC: no CSRF token);
`/shop/checkout`, which sends a guest to `/shop/address`; `/my/address/country_info/<country>`
(portal/controllers/portal.py, the states); `/shop/address/submit` (website_sale/controllers/main.py
`shop_address_submit`, a form post with the page's CSRF token); `/shop/payment`;
`/shop/payment/transaction/<order>` (website_sale/controllers/payment.py, the parameters of
payment/static/src/interactions/payment_form.js); `/payment/demo/simulate_payment` (payment_demo, as
payment_demo_mixin.js does); `/payment/status` and `/payment/status/poll` (payment/controllers/
post_processing.py: the poll confirms the order, which logs the purchase events); `/shop/payment/validate`,
which lands on `/shop/confirmation`.

Every request carries the load-test key, `traffic: virtual` and the run ID (docs/ai/02_CODING_STANDARDS.md
§6), so the module tags its events `traffic=virtual` with `labels.run_id`. Run ID: `LOST_DEMAND_RUN_ID`, or
`locust-<UTC time>` when unset.

Set by `shop shoppers run` (Task 8.0b): `LOST_DEMAND_TRAFFIC_STREAM`, the seeded stream of the shoppers'
choices (protocol §3; the run ID when unset); `LOST_DEMAND_SHOPPER_VARIANT`, a variant of the shopper model;
`LOST_DEMAND_REQUEST_LOG`, the file that receives one row per request (shoptools/request_log.py).

Run it from WSL (loadtest/README.md): `locust -f loadtest/locustfile.py`, then open http://localhost:8089.
"""

from __future__ import annotations

import itertools
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from locust import HttpUser, events, task

from shoptools import request_log, shoppers, stack
from shoptools.envfile import parse_env
from shoptools.eval.baseline_search import BaselineError, parse_shop_page

REPO_ROOT = Path(__file__).resolve().parents[1]

# The module's evaluation headers (services/shop_search.py, services/events.py), honoured only with the key.
KEY_HEADER = "X-Lost-Demand-Key"
TRAFFIC_HEADER = "X-Lost-Demand-Traffic"
RUN_HEADER = "X-Lost-Demand-Run"
PRODUCT_PAGE_MARKER = 'id="product_detail"'
CONFIRMATION = "/shop/confirmation"
POLL_TRIES = 5
# The poll answers the error "retry" when the database is busy; the browser polls again (payment/static/src/
# interactions/post_processing.js), so the shopper does too.
RETRY = "retry"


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


MODEL = shoppers.read_model(REPO_ROOT, os.environ.get("LOST_DEMAND_SHOPPER_VARIANT", ""))
POOL, LABELS = shoppers.read_traffic_pool(REPO_ROOT)
SAMPLER = shoppers.QuerySampler(POOL, MODEL.zipf_s, MODEL.seed)
RUN_ID = os.environ.get("LOST_DEMAND_RUN_ID") or datetime.now(UTC).strftime("locust-%Y%m%dT%H%M%SZ")
TRAFFIC_STREAM = os.environ.get("LOST_DEMAND_TRAFFIC_STREAM") or RUN_ID
HEADERS = {KEY_HEADER: _load_test_key(), TRAFFIC_HEADER: "virtual", RUN_HEADER: RUN_ID}
_SHOPPER_NUMBERS = itertools.count(1)
# (country id, state id) of the synthetic guest address, read once from the shop and shared by all shoppers.
_ADDRESS_IDS: list[tuple[int, int]] = []

if os.environ.get("LOST_DEMAND_REQUEST_LOG"):
    _LOG = request_log.RequestLogWriter(Path(os.environ["LOST_DEMAND_REQUEST_LOG"]), time.monotonic)
    events.test_start.add_listener(lambda **_: _LOG.restart())
    events.request.add_listener(_LOG.on_request)
    events.quitting.add_listener(lambda **_: _LOG.close())


class Shopper(HttpUser):
    host = stack.ODOO_URL.replace("127.0.0.1", "localhost")

    def on_start(self) -> None:
        self.number = next(_SHOPPER_NUMBERS)
        self.rng = shoppers.shopper_rng(MODEL.seed, TRAFFIC_STREAM, self.number)
        self.visits = 0

    def wait_time(self) -> float:  # between two visits
        return shoppers.think_time(MODEL, self.rng)

    def _pause(self) -> None:
        # Locust patches `time.sleep` with gevent: the other shoppers keep running meanwhile.
        time.sleep(shoppers.think_time(MODEL, self.rng))

    @task
    def visit(self) -> None:
        self.client.cookies.clear()  # a new visit is a new Odoo session
        self.visits += 1
        has_cart = False
        for attempt in range(MODEL.max_searches):
            if attempt:
                self._pause()
            query = SAMPLER.draw(self.rng)
            page = self._search(shoppers.typed_text(query, MODEL, self.rng))
            if page is None:
                return
            links = shoppers.parse_result_links(page)
            if links:
                labels = LABELS.get(query.query_id, {})
                for link in shoppers.choose_clicks(links, labels, MODEL, self.rng):
                    self._pause()
                    product = self._open_product(link)
                    label = labels.get(link.template_id, shoppers.UNJUDGED)
                    if product and product.purchasable and shoppers.adds_to_cart(label, MODEL, self.rng):
                        self._pause()
                        has_cart = self._add_to_cart(product) or has_cart
                break
            if not shoppers.retries_after_zero_results(MODEL, self.rng):
                break
        if has_cart and shoppers.checks_out(MODEL, self.rng):
            self._pause()
            self._checkout()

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

    def _open_product(self, link: shoppers.ResultLink) -> shoppers.ProductPage | None:
        with self.client.get(
            link.url, headers=HEADERS, name="/shop/[product]?sid=[sid]&pos=[pos]", catch_response=True
        ) as response:
            product = shoppers.parse_product_page(response.text) if response.status_code == 200 else None
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")
            elif PRODUCT_PAGE_MARKER not in response.text or product is None:
                response.failure("not a product page")
            else:
                response.success()
            return product

    def _rpc(self, path: str, params: dict[str, Any], name: str, retry_ok: bool = False) -> Any:
        """A JSON-RPC call as Odoo's `rpc()` makes it; None (and a failure) on any error.

        With `retry_ok`, Odoo's "retry" error is no failure: the answer is `{"state": "retry"}`.
        """
        body = {"jsonrpc": "2.0", "method": "call", "id": 1, "params": params}
        with self.client.post(path, json=body, headers=HEADERS, name=name, catch_response=True) as response:
            try:
                answer = response.json()
            except ValueError:
                response.failure(f"status {response.status_code}, not JSON")
                return None
            message = answer.get("error", {}).get("data", {}).get("message", "") if "error" in answer else ""
            if retry_ok and message == RETRY:
                response.success()
                return {"state": RETRY}
            if response.status_code != 200 or "error" in answer:
                response.failure(f"status {response.status_code} {message}".strip())
                return None
            response.success()
            return answer.get("result", {})

    def _add_to_cart(self, product: shoppers.ProductPage) -> bool:
        params = {"product_template_id": product.template_id, "product_id": product.variant_id, "quantity": 1}
        result = self._rpc("/shop/cart/add", params, "/shop/cart/add")
        return bool(result) and float(result.get("quantity") or 0) > 0  # Odoo may add 0 (no stock left)

    def _page(self, path: str, name: str, expect: str | None = None) -> str | None:
        with self.client.get(path, headers=HEADERS, name=name, catch_response=True) as response:
            if response.status_code != 200:
                response.failure(f"status {response.status_code}")
                return None
            if expect is not None and not response.url.split("?")[0].endswith(expect):
                response.failure(f"landed on {response.url}, expected {expect}")
                return None
            response.success()
            return response.text

    def _address_ids(self, address_page: str) -> tuple[int, int] | None:
        if not _ADDRESS_IDS:
            country_id = shoppers.parse_country_id(address_page, MODEL.country_code)
            if country_id is None:
                return None
            info = self._rpc(
                f"/my/address/country_info/{country_id}",
                {"address_type": "billing"},
                "/my/address/country_info/[country]",
            )
            state_id = next(
                (state[0] for state in (info or {}).get("states", []) if state[2] == MODEL.state_code), None
            )
            if state_id is None:
                return None
            _ADDRESS_IDS.append((country_id, int(state_id)))
        return _ADDRESS_IDS[0]

    def _checkout(self) -> None:
        address_page = self._page("/shop/checkout", "/shop/checkout", expect="/shop/address")
        csrf_token = address_page and shoppers.parse_csrf_token(address_page)
        ids = address_page and self._address_ids(address_page)
        if not address_page or not csrf_token or not ids:
            return
        self._pause()  # filling in the form
        form = shoppers.guest_address(RUN_ID, self.number, self.visits, ids[0], ids[1], csrf_token)
        with self.client.post(
            "/shop/address/submit",
            data=form,
            headers=HEADERS,
            name="/shop/address/submit",
            catch_response=True,
        ) as response:
            try:
                feedback = json.loads(response.text)
            except ValueError:
                feedback = {}
            if response.status_code != 200 or "redirectUrl" not in feedback:
                response.failure(
                    f"status {response.status_code}: {feedback.get('invalid_fields', response.text[:80])}"
                )
                return
            response.success()
        if self._page(feedback["redirectUrl"], "/shop/checkout?try_skip_step=true") is None:
            return
        payment_page = self._page("/shop/payment", "/shop/payment", expect="/shop/payment")
        if payment_page is None:
            return
        try:
            payment = shoppers.parse_payment_page(payment_page)
        except shoppers.ShopperError as error:
            self._report_failure("/shop/payment (form)", str(error))
            return
        self._pause()  # choosing the payment method
        transaction = self._rpc(
            payment.transaction_route,
            shoppers.transaction_params(payment),
            "/shop/payment/transaction/[order]",
        )
        if not transaction or "reference" not in transaction:
            return
        simulated = {
            "reference": transaction["reference"],
            "payment_details": "4242",
            "simulated_state": "done",
        }
        if self._rpc("/payment/demo/simulate_payment", simulated, "/payment/demo/simulate_payment") is None:
            return
        if self._page("/payment/status", "/payment/status") is None:
            return
        for _ in range(POLL_TRIES):
            status = self._rpc(
                "/payment/status/poll",
                {"csrf_token": payment.csrf_token},
                "/payment/status/poll",
                retry_ok=True,
            )
            if status is None or status.get("state") == "done":
                break
            time.sleep(1)
        if not status or status.get("state") != "done":
            if status is not None:
                self._report_failure(
                    "/payment/status/poll", f"state {status.get('state')} after {POLL_TRIES} polls"
                )
            return
        self._page(payment.landing_route, "/shop/payment/validate", expect=CONFIRMATION)

    def _report_failure(self, name: str, message: str) -> None:
        self.environment.events.request.fire(
            request_type="CHECK", name=name, response_time=0, response_length=0, exception=Exception(message)
        )
