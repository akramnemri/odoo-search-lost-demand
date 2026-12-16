"""`shop scenario full-loop` without the stack (Task 6.4a): a fake Odoo, index, event stream, shop and job."""

from __future__ import annotations

import json
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from shoptools import scenario
from shoptools.cli import main
from shoptools.doctor.system import HttpResponse
from shoptools.scenario import Page, Scenario, ScenarioError

SID = "123e4567-e89b-12d3-a456-426614174000"
RUN = "scenario-full-loop-20261216T120000Z"
LOCATION = 8


class FakeClock:
    def __init__(self, world: World | None = None) -> None:
        self.now = 100.0
        self.world = world

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self.world is not None:
            self.world.tick()


class World:
    """Odoo, the product index, the event stream and the shop, as the scenario sees them."""

    def __init__(self) -> None:
        self.templates: dict[int, dict[str, Any]] = {
            11: {"name": "Blue running shoes for kids size 3 extra", "qty": 4.0, "variants": 1},
            12: {"name": "Paper plates compostable", "qty": 3.0, "variants": 1},
            13: {"name": "Tea set with two colours", "qty": 5.0, "variants": 2},
        }
        self.on_first_page = {11, 12, 13}
        self.on_page_two: set[int] = set()
        self.extra_pages = 0  # result pages after the first
        self.pages_read: list[int] = []
        self.hide_sold_out = False
        self.proposals: list[dict[str, Any]] = [{"id": 1, "product_tmpl_id": [99, "Old"], "run_id": 1}]
        self.clicks = 0
        self.order_state = "draft"
        self.picking_state = "assigned"
        self.receipt_quantity = 7.0
        self.validate_answer: Any = True
        self.job_answers: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str]] = []
        self.pending_quantity: float | None = None
        self.human: list[str] = []  # buyer actions done at the next tick (human mode)

    # Odoo over JSON-2
    def call(self, model: str, method: str, body: dict[str, Any]) -> Any:
        self.calls.append((model, method))
        if model == "product.template" and method == "search":
            return [tid for tid, row in self.templates.items() if row["qty"] >= 1]
        if model == "product.template" and method == "read":
            return [
                {
                    "id": tid,
                    "name": self.templates[tid]["name"],
                    "qty_available": self.templates[tid]["qty"],
                    "product_variant_id": [tid * 10, "variant"],
                    "product_variant_count": self.templates[tid]["variants"],
                }
                for tid in body["ids"]
            ]
        if model == "stock.warehouse":
            return [{"id": 1, "lot_stock_id": [LOCATION, "WH/Stock"]}]
        if model == "stock.quant" and method == "create":
            self.pending_quantity = body["vals_list"][0]["inventory_quantity"]
            self.pending_variant = body["vals_list"][0]["product_id"]
            return [1]
        if model == "stock.quant" and method == "action_apply_inventory":
            self.templates[self.pending_variant // 10]["qty"] = self.pending_quantity
            return None
        if model == "lost_demand.proposal" and method == "search_read":
            if not body["domain"]:
                return [{"id": p["id"], "product_tmpl_id": p["product_tmpl_id"]} for p in self.proposals]
            run_id, template_id = body["domain"][0][2], body["domain"][1][2]
            return [
                {"id": p["id"], "product_qty": 7.0, "partner_id": [5, "Vendor 05 (synthetic)"]}
                for p in self.proposals
                if p["run_id"] == run_id and p["product_tmpl_id"][0] == template_id
            ]
        if model == "lost_demand.proposal" and method == "action_approve":
            self._approve()
            return {"type": "ir.actions.act_window"}
        if model == "lost_demand.proposal" and method == "read":
            proposal = self.proposals[-1]
            order = [40, "P00040"] if proposal.get("state") in ("approved", "ordered") else False
            return [{"id": proposal["id"], "state": proposal.get("state", "draft"), "order_id": order}]
        if model == "purchase.order" and method == "button_confirm":
            self.order_state = "purchase"
            return True
        if model == "purchase.order" and method == "read":
            return [{"id": 40, "state": self.order_state, "picking_ids": [70]}]
        if model == "stock.picking" and method == "button_validate":
            if self.validate_answer is True:
                self._receive()
            return self.validate_answer
        if model == "stock.picking" and method == "read":
            return [{"id": 70, "name": "WH/IN/00070", "state": self.picking_state}]
        if model == "product.product" and method == "read":
            tid = body["ids"][0] // 10
            return [{"id": body["ids"][0], "qty_available": self.templates[tid]["qty"]}]
        raise AssertionError(f"unexpected call {model}.{method}")

    def _approve(self) -> None:
        self.proposals[-1]["state"] = "approved"

    def _receive(self) -> None:
        self.picking_state = "done"
        template_id = self.proposals[-1]["product_tmpl_id"][0]
        self.templates[template_id]["qty"] += self.receipt_quantity

    def tick(self) -> None:
        """The buyer does the next step once it can be done (time passes at every sleep of the scenario)."""
        if not self.human:
            return
        proposal = self.proposals[-1]
        ready = {
            "approve": proposal.get("state") == "draft",
            "confirm": proposal.get("state") == "approved" and self.order_state == "draft",
            "receive": self.order_state == "purchase",
        }[self.human[0]]
        if ready:
            action = self.human.pop(0)
            {"approve": self._approve, "confirm": self._confirm, "receive": self._receive}[action]()

    def _confirm(self) -> None:
        self.order_state = "purchase"

    # Elasticsearch
    def get(self, path: str) -> HttpResponse:
        if path.startswith("shop-products/_search"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)["q"][0]
            tid = int(query.split(":")[1])
            source = {"price": 1.0, "free_qty": self.templates[tid]["qty"]}
            return HttpResponse(200, json.dumps({"hits": {"hits": [{"_source": source}]}}))
        if path.startswith("shop-events/_count"):
            return HttpResponse(200, json.dumps({"count": self.clicks}))
        raise AssertionError(path)

    # the shop
    def new_session(self, traffic: str) -> scenario.Fetch:
        def fetch(path: str) -> Page:
            if path.startswith("/shop?") or path.startswith("/shop/page/"):
                number = 1 if path.startswith("/shop?") else int(path.split("/")[3].split("?")[0])
                self.pages_read.append(number)
                if number == 1:
                    ids = sorted(self.on_first_page)
                elif number <= 1 + self.extra_pages:  # other products, then the ones on page 2
                    ids = [1000 + number] + (sorted(self.on_page_two) if number == 2 else [])
                else:
                    ids = sorted(self.on_first_page)  # past the end: Odoo shows the last page again
                if self.hide_sold_out:
                    ids = [tid for tid in ids if tid not in self.templates or self.templates[tid]["qty"] > 0]
                links = "".join(
                    f'<a href="/shop/product-{tid}?sid={SID}&amp;pos={(number - 1) * 20 + position}">x</a>'
                    for position, tid in enumerate(ids, start=1)
                )
                return Page(200, links, "es_tuned_stock")
            tid = int(path.split("?")[0].rsplit("-", 1)[1])
            if traffic == "virtual":
                self.clicks += 1
            sells = 'id="add_to_cart"' if self.templates[tid]["qty"] > 0 else "schema.org/OutOfStock"
            page = f'<input name="product_id" value="{tid * 10}"/>'
            page += f'<input name="product_template_id" value="{tid}"/>'
            return Page(200, page + sells, "es_tuned_stock")

        return fetch

    # the job
    def run_job(self) -> dict[str, Any]:
        if self.job_answers:
            return self.job_answers.pop(0)
        template_id = next(tid for tid, row in self.templates.items() if row["qty"] <= 0)
        if self.clicks * 2 >= 10:
            self.proposals.append(
                {"id": 2, "product_tmpl_id": [template_id, "x"], "run_id": 7, "state": "draft"}
            )
        return {"busy": False, "run_id": 7, "state": "done", "duration": 0.4, "signal_count": 3}


def make(world: World, auto: bool = True, shoppers: int = 6) -> tuple[Scenario, list[str]]:
    clock = FakeClock(world)
    lines: list[str] = []
    return (
        Scenario(
            call=world.call,
            get=world.get,
            new_session=world.new_session,
            run_job=world.run_job,
            run_id=RUN,
            auto=auto,
            shoppers=shoppers,
            wait_seconds=60.0,
            seed=1,
            write=lines.append,
            clock=clock,
            sleep=clock.sleep,
        ),
        lines,
    )


def run(tmp_path: Path, world: World, **options: Any) -> tuple[int, dict[str, Any], str]:
    subject, lines = make(world, **options)
    code = scenario.run_full_loop(
        tmp_path,
        auto=subject.auto,
        shoppers_count=subject.shoppers,
        write=lines.append,
        scenario=subject,
        now=lambda: datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC),
    )
    meta = json.loads((tmp_path / "results" / RUN / "run.json").read_text(encoding="utf-8"))
    return code, meta, "".join(lines)


def test_query_is_the_first_words_of_the_name() -> None:
    assert scenario.query_of("  ASICS Kid's   Gel-Cumulus 20 GS Running Shoe Blue ") == (
        "ASICS Kid's Gel-Cumulus 20 GS Running"
    )


def test_candidates_skip_proposed_and_multi_variant_products() -> None:
    world = World()
    world.proposals.append({"id": 3, "product_tmpl_id": [12, "Plates"], "run_id": 2})
    assert [row["id"] for row in scenario.candidates(world.call, seed=1)] == [11]


def test_candidates_need_one_product() -> None:
    world = World()
    for row in world.templates.values():
        row["qty"] = 0.0
    with pytest.raises(ScenarioError, match="no published product"):
        scenario.candidates(world.call, seed=1)


def test_auto_run_closes_the_loop(tmp_path: Path) -> None:
    world = World()
    code, meta, output = run(tmp_path, world)
    assert code == 0, output
    assert [stage["name"] for stage in meta["stages"]] == list(scenario.STAGES)
    assert meta["result"] == "passed"
    assert ("lost_demand.proposal", "action_approve") in world.calls
    assert ("purchase.order", "button_confirm") in world.calls
    assert ("stock.picking", "button_validate") in world.calls
    product = meta["facts"]["product"]
    assert world.templates[product["template_id"]]["qty"] == 7.0  # sold out, then the received quantity
    assert meta["facts"]["clicks"] == 6
    assert meta["facts"]["order"] == {"id": 40, "name": "P00040"}
    assert meta["totals"]["total"] == pytest.approx(
        sum(stage["seconds"] for stage in meta["stages"]), abs=0.05
    )
    summary = (tmp_path / scenario.SUMMARY_FILE).read_text(encoding="utf-8")
    assert "`--auto`" in summary and "(human)" not in summary
    assert "Never edited by hand" in summary


def test_human_mode_waits_for_the_buyer_and_calls_no_action(tmp_path: Path) -> None:
    world = World()
    world.human = ["approve", "confirm", "receive"]
    code, meta, output = run(tmp_path, world, auto=False)
    assert code == 0, output
    assert output.count("YOUR TURN") == 3
    assert not {("lost_demand.proposal", "action_approve"), ("purchase.order", "button_confirm")} & set(
        world.calls
    )
    assert ("stock.picking", "button_validate") not in world.calls
    summary = (tmp_path / scenario.SUMMARY_FILE).read_text(encoding="utf-8")
    assert summary.count("(human)") == 3
    assert meta["totals"]["human"] > 0


def test_product_not_found_by_its_name_is_skipped(tmp_path: Path) -> None:
    world = World()
    first = scenario.candidates(world.call, seed=1)[0]["id"]
    before = world.templates[first]["qty"]
    world.on_first_page.discard(first)
    code, meta, output = run(tmp_path, world)
    assert code == 0, output
    assert world.templates[first]["qty"] == before  # never touched
    assert meta["facts"]["product"]["template_id"] != first
    assert "next one" in output


def test_shoppers_click_before_the_product_sells_out(tmp_path: Path) -> None:
    world = World()
    world.hide_sold_out = True  # sold out, the product falls behind the in-stock hits
    code, meta, output = run(tmp_path, world)
    assert code == 0, output
    names = [stage["name"] for stage in meta["stages"]]
    assert names.index("shoppers") < names.index("out_of_stock") < names.index("job")
    product = meta["facts"]["product"]
    assert product["position_sold_out"] is None
    assert product["position_in_stock"] == product["position_restocked"]
    assert f"not in the first {scenario.PAGES} pages any more" in output
    assert f"sold out: beyond page {scenario.PAGES}" in output


def test_no_candidate_found_in_the_pages(tmp_path: Path) -> None:
    world = World()
    world.on_first_page = {999}  # another product
    world.extra_pages = scenario.PAGES + 2  # other products on every page a shopper reads
    code, meta, output = run(tmp_path, world)
    assert code == 1
    assert "no candidate product" in meta["error"]
    assert all(row["qty"] > 0 for row in world.templates.values())  # no stock touched
    assert max(world.pages_read) == scenario.PAGES


def test_shoppers_read_pages_until_the_product(tmp_path: Path) -> None:
    world = World()
    first = scenario.candidates(world.call, seed=1)[0]["id"]
    world.on_first_page.discard(first)
    world.on_page_two.add(first)
    world.extra_pages = 1
    code, meta, output = run(tmp_path, world)
    assert code == 0, output
    assert meta["facts"]["product"]["template_id"] == first
    assert meta["facts"]["product"]["position_in_stock"] > 20  # on page 2
    assert meta["facts"]["engines"]["shoppers"] == {"es_tuned_stock": 12}  # 6 shoppers x 2 pages
    assert "search engines: es_tuned_stock 12" in output


def test_busy_job_is_tried_again(tmp_path: Path) -> None:
    world = World()
    world.job_answers = [{"busy": True}]
    code, _, output = run(tmp_path, world)
    assert code == 0, output
    assert "in progress (try 1 of 3)" in output


def test_too_few_shoppers_give_no_proposal(tmp_path: Path) -> None:
    world = World()
    code, meta, output = run(tmp_path, world, shoppers=2)
    assert code == 1
    assert meta["result"] == "failed"
    assert "proposed nothing" in meta["error"]
    assert [stage["name"] for stage in meta["stages"]] == ["shoppers", "events", "out_of_stock"]
    assert not (tmp_path / scenario.SUMMARY_FILE).exists()
    assert "Stages done: 3 of 9" in output


def test_failed_run_stops(tmp_path: Path) -> None:
    world = World()
    world.job_answers = [
        {"busy": False, "run_id": 7, "state": "failed", "error": "Elasticsearch unreachable"}
    ]
    code, meta, _ = run(tmp_path, world)
    assert code == 1
    assert "ended failed: Elasticsearch unreachable" in meta["error"]


def test_dismissed_proposal_stops_the_human_run(tmp_path: Path) -> None:
    world = World()
    world._approve = lambda: world.proposals[-1].update(state="dismissed")  # type: ignore[method-assign]
    world.human = ["approve"]
    code, meta, _ = run(tmp_path, world, auto=False)
    assert code == 1
    assert "was dismissed" in meta["error"]


def test_receipt_wizard_stops_the_auto_run(tmp_path: Path) -> None:
    world = World()
    world.validate_answer = {"type": "ir.actions.act_window", "res_model": "stock.backorder.confirmation"}
    code, meta, _ = run(tmp_path, world)
    assert code == 1
    assert "with a wizard" in meta["error"]


def test_human_step_times_out(tmp_path: Path) -> None:
    world = World()
    code, meta, _ = run(tmp_path, world, auto=False)
    assert code == 1
    assert "timed out after 60 s waiting for approval" in meta["error"]


def test_cli_refuses_no_shoppers(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["scenario", "full-loop", "--shoppers", "0"]) == 1
    assert "--shoppers must be at least 1" in capsys.readouterr().err
