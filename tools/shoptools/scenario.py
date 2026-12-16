"""`uv run shop scenario full-loop [--auto]`: the lost-demand loop end to end, timed (FR8, FR9, Task 6.4a).

Stages, in order, each timed on this machine's clock (`time.perf_counter`). Demand first, then the stock-out
(supervisor's decision 2026-12-16): sold out, a product comes after every in-stock hit among the 1,000 best
(FR3, tiered rule of `es_tuned_stock`), so shoppers practically cannot find it by search any more (0 of 30
products within 3 result pages, Task 6.4a). The detection rule needs exactly this order: demand inside the
window, and free stock <= 0 now (`services/lost_demand.py`).

0. (untimed) Choose a product: published, storable, one variant, with a vendor, stock >= 1, never proposed (no
   `lost_demand.proposal` in any state), drawn with the seeded stream "scenario-full-loop", whose name's first
   words (the query the shoppers type) find it within PAGES result pages (`traffic: probe` check search).
1. `shoppers`: scripted virtual shoppers (`traffic: virtual`, one Odoo session each, run ID in
   `labels.run_id`): each searches that query, reads the result pages until the product (at most PAGES; each
   page is a `search` event) and opens it (a `click`), then leaves without adding it to the cart. Score per
   shopper: 2 (a click); the default thresholds (score >= 10, >= 2 shoppers) need 5. The engine of every
   search page is recorded.
2. `events`: wait until every click is searchable in `shop-events`.
3. `out_of_stock`: the product sells out: its stock is set to 0 with an inventory adjustment (as `shop probe
   products` does), then the command waits until its index document shows `free_qty <= 0`; a check search
   records where it is now (or that it is beyond PAGES pages).
4. `job`: run the lost-demand job once through `odoo shell` (odoo_scripts/run_lost_demand_job.py); retried
   while a cron run holds the lock. Its run must be `done` and have proposed this product.
5. `approve`, 6. `confirm`, 7. `receipt` (human steps): the buyer approves the proposal (draft RFQ), confirms
   the RFQ and validates the receipt in Odoo; the command waits for each (polling over JSON-2). With `--auto`,
   it does them itself over JSON-2 as the integration user: `lost_demand.proposal.action_approve` (the
   module), `purchase.order.button_confirm` (.odoo-src/odoo/addons/purchase/models/purchase_order.py),
   `stock.picking.button_validate` (stock/models/stock_picking.py; it fills the quantities of a ready receipt
   and marks it picked in `_pre_action_done_hook`). A wizard answer (backorder, reception report) stops it.
8. `reindex`: wait until Odoo's stock is above 0 and the index document shows `free_qty > 0`.
9. `search`: a check search (`traffic: probe`) shows the product, and its page sells it again.

The run leaves real records on the shop database: the run, signal and proposal, a confirmed purchase order and
a done receipt (the restock), and the events (virtual and probe). Stock ends at the received quantity.

Outputs: `results/scenario-full-loop-<UTC time>/run.json` (also on failure, with the stages done) and
`job-shell.log` (git-ignored), and the table `results/summary/scenario-full-loop.md` (passed runs only).
"""

from __future__ import annotations

import http.cookiejar
import json
import platform
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import catalog_import, events, odoodb, probe, probe_events, shoppers, snapshot, stack
from shoptools.data.slice_builder import derived_rng
from shoptools.odoo_scripts.run_lost_demand_job import RESULT_PREFIX

SEED = probe.SEED
STREAM = "scenario-full-loop"
DEFAULT_SHOPPERS = 6
DEFAULT_WAIT_SECONDS = 1800.0  # each human step
INDEX_TIMEOUT_SECONDS = 120.0
EVENT_TIMEOUT_SECONDS = 60.0
POLL_SECONDS = 0.5  # index and event stream
ODOO_POLL_SECONDS = 2.0  # human steps
MAX_CANDIDATES = 30
PAGES = 3  # result pages a shopper looks through for the product
QUERY_WORDS = 6
SHOPPER_PAUSE_SECONDS = 0.5
JOB_TRIES = 3
JOB_RETRY_SECONDS = 10.0
PAGE_TIMEOUT_SECONDS = 30.0
SUMMARY_FILE = Path("results") / "summary" / "scenario-full-loop.md"
JOB_SCRIPT = Path(__file__).parent / "odoo_scripts" / "run_lost_demand_job.py"

TEMPLATE = "product.template"
VARIANT = "product.product"
PROPOSAL = "lost_demand.proposal"
ORDER = "purchase.order"
PICKING = "stock.picking"

STAGES = {
    "shoppers": "Virtual shoppers search and click",
    "events": "Clicks searchable in the event stream",
    "out_of_stock": "Product sold out, index updated",
    "job": "Lost-demand job (odoo shell)",
    "approve": "Proposal approved (draft RFQ)",
    "confirm": "RFQ confirmed",
    "receipt": "Receipt validated",
    "reindex": "Stock > 0 in Odoo and in the index",
    "search": "Search shows the product in stock",
}
HUMAN_STAGES = ("approve", "confirm", "receipt")

Call = catalog_import.Call
Get = probe.Get


class ScenarioError(Exception):
    pass


@dataclass
class Page:
    status: int
    text: str
    engine: str | None


Fetch = Callable[[str], Page]  # path and query -> page, in one shop session
NewSession = Callable[[str], Fetch]  # traffic -> a new shop session
RunJob = Callable[[], dict[str, Any]]


@dataclass
class Stage:
    name: str
    seconds: float
    detail: str


@dataclass
class Timeline:
    clock: Callable[[], float] = time.perf_counter
    stages: list[Stage] = field(default_factory=list)

    def add(self, name: str, started: float, detail: str) -> Stage:
        stage = Stage(name, round(self.clock() - started, 2), detail)
        self.stages.append(stage)
        return stage


@dataclass
class Waiter:
    clock: Callable[[], float] = time.perf_counter
    sleep: Callable[[float], None] = time.sleep

    def until(self, check: Callable[[], Any], timeout: float, interval: float, what: str) -> Any:
        """The first truthy value of `check()`; ScenarioError after `timeout` seconds."""
        deadline = self.clock() + timeout
        while True:
            value = check()
            if value:
                return value
            if self.clock() >= deadline:
                raise ScenarioError(f"timed out after {timeout:.0f} s waiting for {what}")
            self.sleep(interval)


# --- the shop, as a shopper ---


def shop_sessions(key: str, run_id: str, base_url: str = stack.ODOO_URL) -> NewSession:
    """A new shop session (own cookies, so its own Odoo session) per call, with the load-test headers."""

    def new_session(traffic: str) -> Fetch:
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        headers = {
            "User-Agent": "shoptools-scenario",
            probe_events.KEY_HEADER: key,
            probe_events.TRAFFIC_HEADER: traffic,
            probe_events.RUN_HEADER: run_id,
        }

        def fetch(path: str) -> Page:
            request = urllib.request.Request(base_url + path, headers=headers)
            try:
                with opener.open(request, timeout=PAGE_TIMEOUT_SECONDS) as response:
                    text = response.read().decode("utf-8", errors="replace")
                    return Page(response.status, text, response.headers.get(probe_events.ENGINE_USED_HEADER))
            except urllib.error.HTTPError as error:
                return Page(error.code, "", None)
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                raise ScenarioError(
                    f"the shop at {base_url} did not answer ({error}): `uv run shop up`"
                ) from error

        return fetch

    return new_session


def search_path(query: str, page: int = 1) -> str:
    """The shop's search page `page` (route `/shop/page/<int:page>`, website_sale/controllers/main.py)."""
    prefix = "/shop" if page == 1 else f"/shop/page/{page}"
    return f"{prefix}?" + urllib.parse.urlencode({"search": query})


def query_of(name: str) -> str:
    """What the shoppers type: the product name's first words."""
    return " ".join(name.split()[:QUERY_WORDS])


def find_link(
    fetch: Fetch, query: str, template_id: int, pages: int
) -> tuple[shoppers.ResultLink | None, list[str]]:
    """Read the result pages of `query` like a shopper, at most `pages`, until the product's link; returns
    it (None when not found) and the engine of each page read."""
    engines: list[str] = []
    seen: set[int] = set()
    for number in range(1, pages + 1):
        page = fetch(search_path(query, number))
        if page.status != 200:
            raise ScenarioError(
                f"the shop answered HTTP {page.status} to page {number} of the search {query!r}"
            )
        engines.append(page.engine or "unknown")
        new = [link for link in shoppers.parse_result_links(page.text) if link.template_id not in seen]
        if not new:  # past the last page (Odoo shows the last one again, or nothing)
            break
        found = next((link for link in new if link.template_id == template_id), None)
        if found is not None:
            return found, engines
        seen.update(link.template_id for link in new)
    return None, engines


# --- Odoo, over JSON-2 ---


def candidates(call: Call, seed: int) -> list[dict[str, Any]]:
    """Up to MAX_CANDIDATES products the scenario may use, in the order of the seeded draw."""
    domain = [
        ["sale_ok", "=", True],
        ["is_published", "=", True],
        ["is_storable", "=", True],
        ["qty_available", ">=", 1],
        ["seller_ids", "!=", False],
    ]
    ids = sorted(call(TEMPLATE, "search", {"domain": domain}))
    proposed = call(PROPOSAL, "search_read", {"domain": [], "fields": ["product_tmpl_id"]})
    taken = {catalog_import._many2one_id(row["product_tmpl_id"]) for row in proposed}  # noqa: SLF001
    ids = [template_id for template_id in ids if template_id not in taken]
    if not ids:
        raise ScenarioError("no published product with stock and a vendor that was never proposed")
    chosen = derived_rng(seed, STREAM).sample(ids, min(MAX_CANDIDATES, len(ids)))
    fields = ["name", "qty_available", "product_variant_id", "product_variant_count"]
    rows = {row["id"]: row for row in call(TEMPLATE, "read", {"ids": chosen, "fields": fields})}
    # one variant only (not stored, so not in the domain): the receipt and the page are then the same product
    return [rows[template_id] for template_id in chosen if rows[template_id]["product_variant_count"] == 1]


def read_one(call: Call, model: str, record_id: int, fields: list[str]) -> dict[str, Any]:
    rows = call(model, "read", {"ids": [record_id], "fields": fields})
    if not rows:
        raise ScenarioError(f"{model} {record_id} no longer exists")
    return rows[0]


def index_free_qty(get: Get, template_id: int) -> float | None:
    document = probe.indexed_values(get, template_id)
    if document is None or document.get("free_qty") is None:
        return None
    return float(document["free_qty"])


def searchable_clicks(get: Get, run_id: str) -> int:
    query = urllib.parse.urlencode(
        {"q": f'labels.run_id:"{run_id}" AND event.type:click AND traffic:virtual'}
    )
    response = get(f"{events.STREAM}/_count?{query}")
    if response is None or response.status != 200:
        return 0
    return int(response.json().get("count", 0))


# --- the job, in the Odoo container ---


def shell_job_runner(repo_root: Path, db_name: str, log_file: Path) -> RunJob:
    program = JOB_SCRIPT.read_text(encoding="utf-8") + "\nrun_job(env)\n"

    def run_job() -> dict[str, Any]:
        command = odoodb.shell_command(repo_root, db_name)
        try:
            result = subprocess.run(
                command, input=program, capture_output=True, text=True, encoding="utf-8", check=False
            )
        except FileNotFoundError as error:
            raise ScenarioError("docker is not installed") from error
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as log:
            log.write(
                f"### {' '.join(command)} (exit {result.returncode})\n{result.stdout}\n{result.stderr}\n"
            )
        if result.returncode != 0:
            raise ScenarioError(f"odoo shell exited with code {result.returncode}: see {log_file.as_posix()}")
        for line in reversed(result.stdout.splitlines()):
            if line.startswith(RESULT_PREFIX):
                return json.loads(line.removeprefix(RESULT_PREFIX))
        raise ScenarioError(f"the job script printed no result: see {log_file.as_posix()}")

    return run_job


# --- the scenario ---


@dataclass
class Scenario:
    call: Call
    get: Get
    new_session: NewSession
    run_job: RunJob
    run_id: str
    auto: bool
    shoppers: int
    wait_seconds: float
    seed: int = SEED
    write: Callable[[str], object] = sys.stdout.write
    clock: Callable[[], float] = time.perf_counter
    sleep: Callable[[float], None] = time.sleep
    facts: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.timeline = Timeline(self.clock)
        self.waiter = Waiter(self.clock, self.sleep)

    def _find(self, fetch: Fetch, query: str, template_id: int, who: str) -> shoppers.ResultLink | None:
        """find_link(), recording the engine of each search page read (`es_*`, or `odoo_fallback`)."""
        link, engines_read = find_link(fetch, query, template_id, PAGES)
        engines = self.facts.setdefault("engines", {}).setdefault(who, {})
        for engine in engines_read:
            engines[engine] = engines.get(engine, 0) + 1
        return link

    def _done(self, name: str, started: float, detail: str) -> None:
        stage = self.timeline.add(name, started, detail)
        self.write(f"  {STAGES[name]:<40} {stage.seconds:>8.2f} s  {detail}\n")

    def run(self) -> None:
        product = self.choose()
        self.visit(product)
        self.wait_events()
        self.sell_out(product)
        proposal_id = self.detect(product)
        order_id = self.approve(proposal_id)
        self.confirm(order_id)
        self.receive(order_id)
        self.restocked(product)
        self.search_again(product)

    def _index_until(self, template_id: int, check: Callable[[float], bool], what: str) -> float:
        def ready() -> list[float] | None:  # a list, so a quantity of 0 is still a found value
            value = index_free_qty(self.get, template_id)
            return [value] if value is not None and check(value) else None

        return self.waiter.until(ready, INDEX_TIMEOUT_SECONDS, POLL_SECONDS, what)[0]

    def choose(self) -> dict[str, Any]:
        probe_session = self.new_session("probe")
        for candidate in candidates(self.call, self.seed):
            template_id = int(candidate["id"])
            query = query_of(candidate["name"])
            link = self._find(probe_session, query, template_id, "checks")
            if link is None:
                self.write(
                    f"  product {template_id} is not in the first {PAGES} result pages of {query!r}: "
                    "next one\n"
                )
                continue
            product = {
                "template_id": template_id,
                "variant_id": catalog_import._many2one_id(candidate["product_variant_id"]),  # noqa: SLF001
                "name": candidate["name"],
                "query": query,
                "stock_before": float(candidate["qty_available"]),
                "position_in_stock": link.position,
            }
            self.facts["product"] = product
            self.write(
                f"  product {template_id}, stock {product['stock_before']:g}, position {link.position}\n"
            )
            return product
        raise ScenarioError(
            f"no candidate product was found in the first {PAGES} result pages of its own name"
        )

    def sell_out(self, product: dict[str, Any]) -> None:
        started = self.clock()
        template_id = product["template_id"]
        location_id = catalog_import.stock_location(self.call)
        probe.set_stock(self.call, product["variant_id"], location_id, 0.0)
        self._index_until(
            template_id, lambda qty: qty <= 0, f"product {template_id} out of stock in the index"
        )
        link = self._find(self.new_session("probe"), product["query"], template_id, "checks")
        product["position_sold_out"] = link.position if link is not None else None
        where = (
            f"position {link.position}" if link is not None else f"not in the first {PAGES} pages any more"
        )
        self._done("out_of_stock", started, f"stock {product['stock_before']:g} -> 0; search: {where}")

    def visit(self, product: dict[str, Any]) -> None:
        started = self.clock()
        clicks = 0
        for _ in range(self.shoppers):
            fetch = self.new_session("virtual")
            link = self._find(fetch, product["query"], product["template_id"], "shoppers")
            if link is None:
                raise ScenarioError(f"a shopper did not find product {product['template_id']} in the results")
            self.sleep(SHOPPER_PAUSE_SECONDS)
            page = fetch(link.url)
            if page.status != 200 or shoppers.parse_product_page(page.text) is None:
                raise ScenarioError(f"the product page answered HTTP {page.status}")
            clicks += 1
        self.facts["clicks"] = clicks
        engines = ", ".join(
            f"{name} {count}" for name, count in sorted(self.facts["engines"]["shoppers"].items())
        )
        self._done(
            "shoppers",
            started,
            f"{self.shoppers} shoppers, {clicks} clicks, query {product['query']!r}; "
            f"search engines: {engines}",
        )

    def wait_events(self) -> None:
        started = self.clock()
        expected = self.facts["clicks"]
        self.waiter.until(
            lambda: searchable_clicks(self.get, self.run_id) >= expected,
            EVENT_TIMEOUT_SECONDS,
            POLL_SECONDS,
            f"{expected} clicks in the event stream",
        )
        self._done("events", started, f"{expected} clicks")

    def detect(self, product: dict[str, Any]) -> int:
        started = self.clock()
        for attempt in range(1, JOB_TRIES + 1):
            result = self.run_job()
            if not result.get("busy"):
                break
            self.write(f"  a lost-demand run is in progress (try {attempt} of {JOB_TRIES}): waiting\n")
            self.sleep(JOB_RETRY_SECONDS)
        else:
            raise ScenarioError("the lost-demand job stayed locked by another run")
        self.facts["job"] = result
        if result.get("state") != "done":
            raise ScenarioError(f"the lost-demand run ended {result.get('state')}: {result.get('error')}")
        domain = [["run_id", "=", result["run_id"]], ["product_tmpl_id", "=", product["template_id"]]]
        rows = self.call(PROPOSAL, "search_read", {"domain": domain, "fields": ["product_qty", "partner_id"]})
        if not rows:
            raise ScenarioError(
                f"run {result['run_id']} proposed nothing for product {product['template_id']} "
                f"({result.get('signal_count')} signals, {result.get('proposal_count')} proposals): are the "
                "detection thresholds above what the shoppers made (score 2 per click)?"
            )
        proposal = rows[0]
        vendor = proposal["partner_id"][1] if proposal["partner_id"] else "?"
        self.facts["proposal"] = {"id": proposal["id"], "quantity": proposal["product_qty"], "vendor": vendor}
        self._done(
            "job",
            started,
            f"run {result['run_id']} in {float(result.get('duration') or 0):.2f} s (Odoo), "
            f"proposal {proposal['id']}: {proposal['product_qty']:g} from {vendor}",
        )
        return int(proposal["id"])

    def _human(self, instruction: str) -> None:
        self.write(f"  YOUR TURN: {instruction} (waiting up to {self.wait_seconds:.0f} s)\n")

    def approve(self, proposal_id: int) -> int:
        started = self.clock()
        if self.auto:
            self.call(PROPOSAL, "action_approve", {"ids": [proposal_id]})
        else:
            self._human(
                "in Odoo › Purchase › Lost demand › Restock proposals, select the proposal of "
                f"{self.facts['product']['name'][:60]!r} and click Approve"
            )

        def decided() -> dict[str, Any] | None:
            row = read_one(self.call, PROPOSAL, proposal_id, ["state", "order_id"])
            if row["state"] == "dismissed":
                raise ScenarioError(f"proposal {proposal_id} was dismissed")
            return row if row["state"] in ("approved", "ordered") and row["order_id"] else None

        row = self.waiter.until(
            decided, self.wait_seconds, ODOO_POLL_SECONDS, f"approval of proposal {proposal_id}"
        )
        order_id, order_name = int(row["order_id"][0]), row["order_id"][1]
        self.facts["order"] = {"id": order_id, "name": order_name}
        self._done("approve", started, f"draft RFQ {order_name}")
        return order_id

    def confirm(self, order_id: int) -> None:
        started = self.clock()
        name = self.facts["order"]["name"]
        if self.auto:
            self.call(ORDER, "button_confirm", {"ids": [order_id]})
        else:
            self._human(
                f"open the RFQ {name} (Purchase › Orders › Requests for Quotation) and click Confirm Order"
            )

        def confirmed() -> bool:
            state = read_one(self.call, ORDER, order_id, ["state"])["state"]
            if state == "cancel":
                raise ScenarioError(f"the RFQ {name} was cancelled")
            return state == "purchase"

        self.waiter.until(confirmed, self.wait_seconds, ODOO_POLL_SECONDS, f"confirmation of {name}")
        self._done("confirm", started, f"purchase order {name}")

    def receive(self, order_id: int) -> None:
        started = self.clock()
        name = self.facts["order"]["name"]
        picking_ids = read_one(self.call, ORDER, order_id, ["picking_ids"])["picking_ids"]
        if not picking_ids:
            raise ScenarioError(f"the purchase order {name} has no receipt")
        if self.auto:
            open_ids = [
                row["id"]
                for row in self.call(PICKING, "read", {"ids": picking_ids, "fields": ["state"]})
                if row["state"] not in ("done", "cancel")
            ]
            answer = self.call(PICKING, "button_validate", {"ids": open_ids})
            if answer is not True:
                raise ScenarioError(f"Odoo answered the receipt validation with a wizard: {answer!r:.200}")
        else:
            self._human(f"open the receipt of {name} (Receipt button on the order) and click Validate")

        def received() -> list[dict[str, Any]] | None:
            rows = self.call(PICKING, "read", {"ids": picking_ids, "fields": ["name", "state"]})
            return rows if any(row["state"] == "done" for row in rows) else None

        rows = self.waiter.until(received, self.wait_seconds, ODOO_POLL_SECONDS, f"the receipt of {name}")
        receipt = ", ".join(row["name"] for row in rows if row["state"] == "done")
        self.facts["receipt"] = receipt
        self._done("receipt", started, f"receipt {receipt} done")

    def restocked(self, product: dict[str, Any]) -> None:
        started = self.clock()
        variant_id = product["variant_id"]

        def in_stock() -> float | None:
            quantity = float(read_one(self.call, VARIANT, variant_id, ["qty_available"])["qty_available"])
            return quantity if quantity > 0 else None

        stock = self.waiter.until(in_stock, INDEX_TIMEOUT_SECONDS, POLL_SECONDS, "stock above 0 in Odoo")
        indexed = self._index_until(
            product["template_id"],
            lambda qty: qty > 0,
            f"product {product['template_id']} in stock in the index",
        )
        self.facts["stock_after"] = stock
        self._done("reindex", started, f"Odoo stock {stock:g}, index free_qty {indexed:g}")

    def search_again(self, product: dict[str, Any]) -> None:
        started = self.clock()
        fetch = self.new_session("probe")
        link = self._find(fetch, product["query"], product["template_id"], "checks")
        if link is None:
            raise ScenarioError(
                f"product {product['template_id']} is not in the first {PAGES} result pages any more"
            )
        page = fetch(link.url)
        sold = shoppers.parse_product_page(page.text) if page.status == 200 else None
        if sold is None or not sold.purchasable:
            raise ScenarioError(f"the page of product {product['template_id']} still does not sell it")
        product["position_restocked"] = link.position
        self._done(
            "search",
            started,
            f"position {link.position} (before: {product['position_in_stock']}; sold out: "
            f"{product['position_sold_out'] or f'beyond page {PAGES}'}), page sells it",
        )


# --- outputs ---


def total_seconds(stages: list[Stage]) -> dict[str, float]:
    human = sum(stage.seconds for stage in stages if stage.name in HUMAN_STAGES)
    total = sum(stage.seconds for stage in stages)
    return {"total": round(total, 2), "human": round(human, 2), "machine": round(total - human, 2)}


def render_summary(meta: dict[str, Any]) -> str:
    git = meta["git"]
    short = git[:7] + ("-dirty" if git.endswith("-dirty") else "")
    stages = [Stage(**stage) for stage in meta["stages"]]

    def human(name: str) -> str:
        return " (human)" if name in HUMAN_STAGES and not meta["auto"] else ""

    rows = "".join(
        f"| {number} | {STAGES[stage.name]}{human(stage.name)} | {stage.seconds:.2f} s | {stage.detail} |\n"
        for number, stage in enumerate(stages, start=1)
    )
    totals = meta["totals"]
    mode = (
        "`--auto` (approval, confirmation and receipt over JSON-2)" if meta["auto"] else "human steps in Odoo"
    )
    return (
        "# Full lost-demand loop (FR8, FR9)\n\n"
        "Generated by `uv run shop scenario full-loop` from run folder "
        f"`results/{meta['run_id']}/` (git {short}). Never edited by hand.\n\n"
        "What is measured: each stage of the loop on this machine's clock, from the command's action (or its "
        "instruction to the buyer) until Odoo, the index or the event stream shows the result (polled every "
        f"{POLL_SECONDS} s; the buyer's steps every {ODOO_POLL_SECONDS:g} s). Mode: {mode}.\n\n"
        "| # | Stage | Time | Detail |\n|---:|---|---:|---|\n"
        f"{rows}\n"
        f"Total {totals['total']:.2f} s, of which the buyer's steps {totals['human']:.2f} s and the rest "
        f"{totals['machine']:.2f} s.\n\n"
        f"Run: {meta['start']}, database `{meta['database']}`, {meta['shoppers']} virtual shoppers "
        f"(run ID in `labels.run_id`), seed {meta['seed']}, {meta['machine']}. The product, its vendor and "
        "stock are synthetic (ESCI catalog slice). The run leaves its records in Odoo (proposal, purchase "
        "order, receipt).\n"
    )


def _now_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def run_full_loop(
    repo_root: Path,
    auto: bool,
    shoppers_count: int = DEFAULT_SHOPPERS,
    wait_seconds: float = DEFAULT_WAIT_SECONDS,
    seed: int = SEED,
    write: Callable[[str], object] = sys.stdout.write,
    scenario: Scenario | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    started_at = now()
    run_id = f"scenario-full-loop-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    folder = repo_root / "results" / run_id
    database = "?"
    error: str | None = None
    try:
        if scenario is None:
            settings = odoodb.read_settings(repo_root / ".env")
            database = settings.db_name
            scenario = Scenario(
                call=catalog_import.json2_caller(repo_root),
                get=probe.es_getter(repo_root),
                new_session=shop_sessions(probe_events.load_test_key(repo_root), run_id),
                run_job=shell_job_runner(repo_root, settings.db_name, folder / "job-shell.log"),
                run_id=run_id,
                auto=auto,
                shoppers=shoppers_count,
                wait_seconds=wait_seconds,
                seed=seed,
                write=write,
            )
        mode = "--auto" if auto else "human steps"
        write(f"Full lost-demand loop, run {run_id} ({mode}).\n")
        scenario.run()
    except (
        ScenarioError,
        probe.ProbeError,
        odoodb.SetupError,
        catalog_import.CatalogImportError,
    ) as caught:
        error = str(caught)
        write(f"shop scenario full-loop: {error}\n")
    stages = scenario.timeline.stages if scenario is not None else []
    meta = {
        "kind": "scenario-full-loop",
        "run_id": run_id,
        "command": "uv run shop scenario full-loop"
        + (" --auto" if auto else "")
        + f" --shoppers {shoppers_count} --wait {wait_seconds:g} --seed {seed}",
        "result": "failed" if error else "passed",
        "error": error,
        "git": snapshot.git_sha(repo_root),
        "auto": auto,
        "shoppers": shoppers_count,
        "seed": seed,
        "stream": STREAM,
        "database": database,
        "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "start": _now_text(started_at),
        "end": _now_text(now()),
        "stages": [asdict(stage) for stage in stages],
        "totals": total_seconds(stages),
        "facts": scenario.facts if scenario is not None else {},
    }
    probe._write_text(folder / "run.json", json.dumps(meta, indent=2) + "\n")  # noqa: SLF001
    if error:
        write(f"Stages done: {len(stages)} of {len(STAGES)}; run folder: results/{run_id}/\n")
        return 1
    probe._write_text(repo_root / SUMMARY_FILE, render_summary(meta))  # noqa: SLF001
    totals = meta["totals"]
    write(
        f"Loop closed in {totals['total']:.2f} s (buyer {totals['human']:.2f} s, "
        f"the rest {totals['machine']:.2f} s). "
        f"Table: {SUMMARY_FILE.as_posix()}; run folder: results/{run_id}/\n"
    )
    return 0
