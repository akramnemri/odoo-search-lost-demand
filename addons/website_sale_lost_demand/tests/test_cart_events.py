"""Cart and purchase events (Task 4.4): the cart routes log `add_to_cart` / `remove_from_cart` and store the
session on the order; confirming a shop order logs one `purchase` event per product line.

No Elasticsearch here: the events are read from the outbox table (test_events.py covers the flush job).
HttpCase requests run on a test cursor: their "commit" runs the pre-commit callbacks, so the outbox rows of
a cart route are in the table when the call returns. A confirmation made in the test itself writes its rows
when the test calls `cr.flush()`, which runs the pre-commit callbacks.
"""

import re

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tests.common import JsonRpcException

from ..controllers import main as controller
from ..models.event_outbox import LOST, PENDING_KEY
from ..services.events import RUN_HEADER, TRAFFIC_HEADER
from ..services.shop_search import KEY_HEADER
from . import test_shop_search as search_tests  # a module, so its test class is not collected twice
from .test_events import SECRET, outbox_events

SCHEMA_FIELDS = {"@timestamp", "event", "source", "traffic", "labels", "session", "product", "cart", "order"}
SESSION = "b" * 64  # a stored session hash (64 hex characters)


def make_products(env, prices, published=True):
    category = env["product.public.category"].create({"name": "Zqc Teapots"})
    return [
        env["product.template"].create(
            {
                "name": f"Zqc teapot {index}",
                "list_price": price,
                "type": "consu",
                "sale_ok": True,
                "is_published": published,
                "default_code": f"B00ZQC{index}",
                "brand": "Zqc",
                "public_categ_ids": [(6, 0, category.ids)],
                "taxes_id": [(5, 0, 0)],  # no tax: line totals are price x quantity
            }
        )
        for index, price in enumerate(prices)
    ]


def of_type(events, *types):
    return [event for event in events if event["event"]["type"] in types]


@tagged("post_install", "-at_install")
class TestCartEvents(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.teapots = make_products(cls.env, [12.5, 40.0])
        cls.hidden = make_products(cls.env, [9.0], published=False)[0]
        cls.website = cls.env["website"].get_current_website()

    def setUp(self):
        super().setUp()
        self.patch(controller, "load_test_key", lambda environ: search_tests.KEY)
        self.patch(controller, "event_secret", lambda: SECRET)

    def events(self):
        return outbox_events(self.env)

    def rpc(self, route, headers=None, **params):
        return self.make_jsonrpc_request(route, params, headers=headers)

    def add(self, template, quantity=1, headers=None):
        return self.rpc(
            "/shop/cart/add",
            headers=headers,
            product_template_id=template.id,
            product_id=template.product_variant_id.id,
            quantity=quantity,
        )

    def cart(self):
        self.env.invalidate_all()
        return self.env["sale.order"].sudo().search([("website_id", "!=", False)], order="id desc", limit=1)

    def line_of(self, template):
        return self.cart().order_line.filtered(lambda line: line.product_id.product_tmpl_id == template)

    # --- cart ---

    def test_an_add_to_cart_event_per_add(self):
        teapot = self.teapots[0]
        self.add(teapot, 2)
        self.add(teapot, 1)

        first, second = self.events()
        for event, quantity in ((first, 2), (second, 1)):
            self.assertEqual(event["event"]["type"], "add_to_cart")
            self.assertEqual(event["cart"], {"quantity": quantity})
            self.assertEqual((event["source"], event["traffic"]), ("shop", "human"))
            self.assertLessEqual(set(event), SCHEMA_FIELDS)
        self.assertEqual(
            first["product"],
            {
                "id": str(teapot.id),
                "ref": "B00ZQC0",
                "category": "Zqc Teapots",
                "brand": "Zqc",
                "price": 12.5,
                "in_stock": True,
            },
        )
        self.assertEqual(self.line_of(teapot).product_uom_qty, 3)

    def test_the_order_keeps_the_session_hash_of_its_cart_events(self):
        self.add(self.teapots[0])

        [event] = self.events()
        self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", event["session"]["id"]))
        order = self.cart()
        self.assertEqual(order.lost_demand_session_id, event["session"]["id"])
        self.assertEqual((order.lost_demand_traffic, order.lost_demand_run_id), ("human", False))

    def test_lowering_a_quantity_is_a_remove_from_cart(self):
        teapot = self.teapots[1]
        self.add(teapot, 5)
        self.rpc("/shop/cart/update", line_id=self.line_of(teapot).id, quantity=2)
        self.rpc("/shop/cart/update", line_id=self.line_of(teapot).id, quantity=0)

        events = self.events()
        self.assertEqual(
            [(event["event"]["type"], event["cart"]["quantity"]) for event in events],
            [("add_to_cart", 5), ("remove_from_cart", 3), ("remove_from_cart", 2)],
        )
        self.assertEqual({event["product"]["id"] for event in events}, {str(teapot.id)})
        self.assertFalse(self.line_of(teapot))

    def test_raising_a_quantity_in_the_cart_is_an_add_to_cart(self):
        teapot = self.teapots[0]
        self.add(teapot, 1)
        self.rpc("/shop/cart/update", line_id=self.line_of(teapot).id, quantity=4)

        self.assertEqual(
            [(event["event"]["type"], event["cart"]["quantity"]) for event in self.events()],
            [("add_to_cart", 1), ("add_to_cart", 3)],
        )

    def test_clearing_the_cart_removes_each_product(self):
        self.add(self.teapots[0], 2)
        self.add(self.teapots[1], 1)
        self.rpc("/shop/cart/clear")

        removed = of_type(self.events(), "remove_from_cart")
        self.assertEqual(
            sorted((event["product"]["id"], event["cart"]["quantity"]) for event in removed),
            sorted([(str(self.teapots[0].id), 2), (str(self.teapots[1].id), 1)]),
        )

    def test_an_unchanged_cart_logs_nothing(self):
        teapot = self.teapots[0]
        self.add(teapot, 2)
        self.rpc("/shop/cart/update", line_id=self.line_of(teapot).id, quantity=2)
        self.rpc("/shop/cart/update", line_id=999_999_999, quantity=3)  # a line that does not exist

        self.assertEqual(len(self.events()), 1)

    def test_a_refused_add_logs_nothing(self):
        with self.assertRaises(JsonRpcException):
            self.add(self.hidden)  # unpublished: Odoo refuses it

        self.assertEqual(self.events(), [])

    def test_without_the_secret_no_event_and_no_session_on_the_order(self):
        self.patch(controller, "event_secret", lambda: "")
        self.add(self.teapots[0])

        self.assertEqual(self.events(), [])
        self.assertFalse(self.cart().lost_demand_session_id)

    def test_the_load_test_key_sets_traffic_and_run_on_events_and_order(self):
        headers = {KEY_HEADER: search_tests.KEY, TRAFFIC_HEADER: "virtual", RUN_HEADER: "locust-20261203"}
        self.add(self.teapots[0], headers=headers)

        [event] = self.events()
        self.assertEqual((event["traffic"], event["labels"]), ("virtual", {"run_id": "locust-20261203"}))
        order = self.cart()
        self.assertEqual(
            (order.lost_demand_traffic, order.lost_demand_run_id), ("virtual", "locust-20261203")
        )

    def test_an_event_error_never_breaks_the_cart(self):
        lost = LOST.total
        Index = type(self.env["lost_demand.product.index"])
        self.patch(Index, "_event_product_facts", lambda self, templates: 1 / 0)

        values = self.add(self.teapots[0], 2)

        self.assertEqual(values["quantity"], 2)
        self.assertEqual(self.events(), [])
        self.assertEqual(LOST.total, lost + 1)

    # --- from the cart to the purchase ---

    def test_a_confirmed_cart_gives_one_purchase_per_line_with_the_cart_session(self):
        self.add(self.teapots[0], 2)
        self.add(self.teapots[1], 1)
        order = self.cart()
        session_id = self.events()[0]["session"]["id"]

        order.action_confirm()
        self.env.cr.flush()  # runs the pre-commit callbacks: the outbox rows

        purchases = of_type(self.events(), "purchase")
        self.assertEqual(
            sorted((event["product"]["id"], event["order"]["line_amount"]) for event in purchases),
            sorted([(str(self.teapots[0].id), 25.0), (str(self.teapots[1].id), 40.0)]),
        )
        self.assertEqual({event["order"]["id"] for event in purchases}, {order.name})
        self.assertEqual({event["session"]["id"] for event in purchases}, {session_id})
        self.assertEqual({event["traffic"] for event in purchases}, {"human"})

    def test_an_unpaid_cart_gives_no_purchase(self):
        self.add(self.teapots[0], 2)
        order = self.cart()
        # The shopper reached the payment step and left: a draft transaction, the order still a quotation.
        provider = self.env["payment.provider"].sudo().search([("code", "=", "demo")], limit=1)
        if provider.payment_method_ids:
            self.env["payment.transaction"].sudo().create(
                {
                    "provider_id": provider.id,
                    "payment_method_id": provider.payment_method_ids[:1].id,
                    "amount": order.amount_total,
                    "currency_id": order.currency_id.id,
                    "partner_id": order.partner_id.id,
                    "sale_order_ids": [(6, 0, order.ids)],
                }
            )
        self.env.cr.flush()

        self.assertEqual(order.state, "draft")
        self.assertEqual(of_type(self.events(), "purchase"), [])

    def test_reordering_a_past_order_logs_its_adds(self):
        self.add(self.teapots[0], 3)
        past = self.cart()
        past.action_confirm()
        self.env.cr.flush()
        self.env.cr.execute("DELETE FROM lost_demand_event_outbox")
        token = past._portal_ensure_token()

        self.rpc("/my/orders/reorder", order_id=past.id, access_token=token)

        [event] = self.events()
        self.assertEqual((event["event"]["type"], event["cart"]["quantity"]), ("add_to_cart", 3))
        self.assertNotEqual(self.cart(), past)


@tagged("post_install", "-at_install")
class TestPurchaseEvents(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.teapots = make_products(cls.env, [12.5, 40.0])
        cls.website = cls.env["website"].get_current_website()
        cls.partner = cls.env["res.partner"].create({"name": "Synthetic shopper"})
        cls.carrier_product = cls.env["product.product"].create(
            {"name": "Zqc delivery", "type": "service", "list_price": 5.0, "taxes_id": [(5, 0, 0)]}
        )

    def order(self, website=True, session=SESSION, traffic="human", run_id=False):
        lines = [
            (0, 0, {"product_id": self.teapots[0].product_variant_id.id, "product_uom_qty": 2}),
            (0, 0, {"display_type": "line_section", "name": "A section"}),
            (0, 0, {"product_id": self.teapots[1].product_variant_id.id, "product_uom_qty": 1}),
            (0, 0, {"display_type": "line_note", "name": "A note"}),
            (
                0,
                0,
                {"product_id": self.carrier_product.id, "product_uom_qty": 1, "is_delivery": True},
            ),
        ]
        return (
            self.env["sale.order"]
            .sudo()
            .create(
                {
                    "partner_id": self.partner.id,
                    "website_id": self.website.id if website else False,
                    "order_line": lines,
                    "lost_demand_session_id": session,
                    "lost_demand_traffic": traffic,
                    "lost_demand_run_id": run_id,
                }
            )
        )

    def purchases(self):
        self.env.cr.flush()  # runs the pre-commit callbacks: the outbox rows
        return of_type(outbox_events(self.env), "purchase")

    def test_one_purchase_event_per_product_line(self):
        order = self.order(traffic="virtual", run_id="locust-1")
        order.action_confirm()

        purchases = self.purchases()
        self.assertEqual(len(purchases), 2)  # no section, note or delivery line
        by_product = {event["product"]["id"]: event for event in purchases}
        first = by_product[str(self.teapots[0].id)]
        self.assertEqual(first["order"], {"id": order.name, "line_amount": 25.0})
        self.assertEqual(
            by_product[str(self.teapots[1].id)]["order"], {"id": order.name, "line_amount": 40.0}
        )
        self.assertEqual(first["session"], {"id": SESSION})
        self.assertEqual((first["traffic"], first["labels"]), ("virtual", {"run_id": "locust-1"}))
        self.assertEqual(first["product"]["category"], "Zqc Teapots")
        self.assertEqual(len({event["event"]["id"] for event in purchases}), 2)
        self.assertLessEqual(set(first), SCHEMA_FIELDS)
        self.assertNotIn("cart", first)

    def test_line_amounts_are_the_line_totals(self):
        order = self.order()
        order.order_line.filtered(lambda line: line.product_id == self.teapots[1].product_variant_id).write(
            {"price_unit": 33.333, "product_uom_qty": 3}
        )
        order.action_confirm()

        amounts = {event["product"]["id"]: event["order"]["line_amount"] for event in self.purchases()}
        line = order.order_line.filtered(lambda line: line.product_id == self.teapots[1].product_variant_id)
        self.assertEqual(amounts[str(self.teapots[1].id)], order.currency_id.round(line.price_total))
        self.assertEqual(amounts[str(self.teapots[1].id)], 100.0)

    def test_a_back_office_order_gives_no_event(self):
        self.order(website=False).action_confirm()

        self.assertEqual(self.purchases(), [])

    def test_an_order_without_a_session_hash_gives_no_event(self):
        self.order(session=False).action_confirm()

        self.assertEqual(self.purchases(), [])

    def test_a_failed_confirmation_gives_no_event(self):
        order = self.order()
        SaleOrder = type(self.env["sale.order"])

        def refuse(self):
            raise UserError("refused for the test")

        self.patch(SaleOrder, "_action_confirm", refuse)
        with self.assertRaises(UserError):
            order.action_confirm()

        # Nothing was even queued for this transaction: the events come after Odoo's confirmation.
        self.assertFalse(self.env.cr.precommit.data.get(PENDING_KEY))

    def test_a_quotation_never_confirmed_gives_no_event(self):
        self.order()

        self.assertEqual(self.purchases(), [])

    def test_an_event_error_never_breaks_the_confirmation(self):
        lost = LOST.total
        Index = type(self.env["lost_demand.product.index"])
        self.patch(Index, "_event_product_facts", lambda self, templates: 1 / 0)
        order = self.order()

        self.assertTrue(order.action_confirm())

        self.assertEqual(order.state, "sale")
        self.assertEqual(self.purchases(), [])
        self.assertEqual(LOST.total, lost + 1)

    def test_shoppers_cannot_read_the_session_hash(self):
        self.assertEqual(self.env["sale.order"]._fields["lost_demand_session_id"].groups, "base.group_system")
