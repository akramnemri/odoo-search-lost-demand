"""Restock proposals (Task 6.3, FR9): made by the lost-demand job, approved into draft RFQs per vendor or
dismissed with a reason. Buttons are called through `call_kw`, as the web client does.

Elasticsearch is the fake client of test_lost_demand_detector.py: each product given has that many add-to-cart
events (2 sessions), so a product with 3 is out-of-stock demand (score 15) with add_to_cart = 3.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from ..models import res_config_settings as settings_module
from ..models.lost_demand_proposal import ORIGIN
from .fake_es import FakeEsService
from .test_lost_demand_detector import END
from .test_lost_demand_job import SwitchableClient


@tagged("post_install", "-at_install")
class TestRestockProposals(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env["res.partner"]
        cls.vendor_a = Partner.create({"name": "Zqp vendor A"})
        cls.vendor_b = Partner.create({"name": "Zqp vendor B"})

        def product(name, vendor=None, min_qty=1.0):
            values = {"name": name, "type": "consu", "is_storable": True, "sale_ok": True}
            if vendor:
                values["seller_ids"] = [(0, 0, {"partner_id": vendor.id, "min_qty": min_qty, "price": 4.0})]
            return cls.env["product.template"].create(values)

        cls.kettle = product("Zqp kettle", cls.vendor_a)
        cls.teapot = product("Zqp teapot", cls.vendor_a, min_qty=10.0)
        cls.lamp = product("Zqp lamp", cls.vendor_b)
        cls.orphan = product("Zqp orphan")  # no vendor
        cls.Run = cls.env["lost_demand.run"]
        cls.Proposal = cls.env["lost_demand.proposal"]
        cls.buyer = new_test_user(
            cls.env, login="zqp_buyer", groups="base.group_user,purchase.group_purchase_user"
        )
        cls.manager = new_test_user(
            cls.env, login="zqp_manager", groups="website_sale_lost_demand.group_lost_demand_manager"
        )
        cls.employee = new_test_user(cls.env, login="zqp_employee", groups="base.group_user")

    def setUp(self):
        super().setUp()
        # the development server's cron thread also runs this module's crons on the test database (Odoo's cron
        # database list ignores dbfilter), so a real run may already be stored: start from empty tables
        for model in ("lost_demand.proposal", "lost_demand.signal", "lost_demand.run"):
            self.env[model].search([]).unlink()
        demand = {self.kettle.id: 3, self.teapot.id: 3, self.lamp.id: 3, self.orphan.id: 3}
        self.client = SwitchableClient(demand)
        patcher = patch.object(
            settings_module, "get_es_service", return_value=FakeEsService(cluster=self.client)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def proposal(self, template):
        return self.Proposal.search([("product_tmpl_id", "=", template.id)], order="id desc", limit=1)

    def approve(self, proposals, user=None):
        return call_kw(self.Proposal.with_user(user or self.buyer), "action_approve", [proposals.ids], {})

    def test_the_job_proposes_for_out_of_stock_products_with_a_vendor(self):
        run = self.Run._run_job("cron", end=END)

        self.assertEqual((run.proposal_count, run.no_vendor_count), (3, 1))
        self.assertFalse(self.proposal(self.orphan))
        kettle = self.proposal(self.kettle)
        self.assertEqual(
            (
                kettle.partner_id,
                kettle.add_to_cart,
                kettle.window_days,
                kettle.suggested_qty,
                kettle.product_qty,
            ),
            (self.vendor_a, 3.0, 7, 6.0, 6.0),  # 3 x 14 / 7
        )
        self.assertEqual((kettle.state, kettle.is_open, kettle.run_id), ("draft", True, run))
        self.assertEqual(kettle.signal_id.key, str(self.kettle.id))
        self.assertEqual(self.proposal(self.teapot).suggested_qty, 10.0)  # the vendor's minimum
        self.assertEqual(self.proposal(self.lamp).suggested_qty, 6.0)

    def test_no_second_proposal_while_one_is_open(self):
        self.Run._run_job("cron", end=END)
        again = self.Run._run_job("cron", end=END + timedelta(hours=1))

        self.assertEqual(again.proposal_count, 0)
        self.assertEqual(self.Proposal.search_count([("product_tmpl_id", "=", self.kettle.id)]), 1)

    def test_two_proposals_of_one_vendor_make_one_draft_rfq_with_two_lines(self):
        self.Run._run_job("cron", end=END)
        kettle, teapot, lamp = (
            self.proposal(self.kettle),
            self.proposal(self.teapot),
            self.proposal(self.lamp),
        )
        kettle.with_user(self.buyer).product_qty = 7.0  # the buyer changes the quantity before approving

        action = self.approve(kettle | teapot | lamp)

        orders = self.env["purchase.order"].search([("id", "in", action["domain"][0][2])])
        self.assertEqual(len(orders), 2)
        order_a = orders.filtered(lambda order: order.partner_id == self.vendor_a)
        self.assertEqual((order_a.state, order_a.origin), ("draft", ORIGIN))
        self.assertEqual(
            sorted(
                (line.product_id.product_tmpl_id.name, line.product_qty, line.price_unit)
                for line in order_a.order_line
            ),
            [("Zqp kettle", 7.0, 4.0), ("Zqp teapot", 10.0, 4.0)],
        )
        self.assertEqual(kettle.order_id, order_a)
        self.assertEqual((kettle.state, kettle.is_open, kettle.decided_by), ("approved", True, self.buyer))
        self.assertEqual(lamp.order_id.partner_id, self.vendor_b)
        self.assertTrue(all(order.state == "draft" for order in orders), "nothing is ever confirmed here")

    def test_approve_extends_our_draft_rfq_and_never_a_hand_made_one(self):
        hand_made = self.env["purchase.order"].create({"partner_id": self.vendor_a.id})
        self.Run._run_job("cron", end=END)
        self.approve(self.proposal(self.kettle))
        ours = self.proposal(self.kettle).order_id

        self.approve(self.proposal(self.teapot))

        self.assertEqual(self.proposal(self.teapot).order_id, ours)
        self.assertEqual(len(ours.order_line), 2)
        self.assertFalse(hand_made.order_line)

    def test_ordered_when_the_buyer_confirms_and_closed_when_received(self):
        self.Run._run_job("cron", end=END)
        kettle = self.proposal(self.kettle)
        self.approve(kettle)

        kettle.order_id.button_confirm()
        self.assertEqual((kettle.state, kettle.is_open), ("ordered", True))

        receipt = kettle.order_id.picking_ids
        receipt.move_ids.quantity = kettle.product_qty
        receipt.button_validate()
        self.assertEqual(kettle.purchase_line_id.qty_received, kettle.product_qty)
        self.assertFalse(kettle.is_open)

    def test_a_cancelled_rfq_closes_the_proposal(self):
        self.Run._run_job("cron", end=END)
        kettle = self.proposal(self.kettle)
        self.approve(kettle)

        kettle.order_id.button_cancel()

        self.assertEqual((kettle.state, kettle.is_open), ("approved", False))
        again = self.Run._run_job("cron", end=END + timedelta(hours=1))
        self.assertEqual(again.proposal_count, 1)
        self.assertNotEqual(self.proposal(self.kettle), kettle)

    def test_dismiss_needs_a_reason_and_only_drafts_change_state(self):
        self.Run._run_job("cron", end=END)
        kettle, teapot = self.proposal(self.kettle), self.proposal(self.teapot)

        action = call_kw(self.Proposal.with_user(self.buyer), "action_open_dismiss", [kettle.ids], {})
        Dismiss = self.env[action["res_model"]].with_user(self.buyer).with_context(action["context"])
        with self.assertRaises(UserError):
            Dismiss.create({"reason": "other"}).action_dismiss()  # "other" needs a note
        wizard = Form(Dismiss)
        wizard.reason = "other"
        wizard.note = "Seasonal product, back in spring"
        wizard.save().action_dismiss()
        self.assertEqual((kettle.state, kettle.is_open, kettle.dismiss_reason), ("dismissed", False, "other"))

        with self.assertRaises(UserError):
            self.approve(kettle)
        self.approve(teapot)
        with self.assertRaises(UserError):
            self.approve(teapot)
        with self.assertRaises(UserError):
            teapot.with_user(self.buyer)._dismiss("discontinued", "")

    def test_a_dismissal_holds_for_one_window(self):
        self.Run._run_job("cron", end=END)
        kettle = self.proposal(self.kettle)
        kettle._dismiss("demand", "")
        kettle.decided_on = (END - timedelta(hours=1)).replace(tzinfo=None)  # Odoo stores naive UTC

        soon = self.Run._run_job("cron", end=END + timedelta(hours=1))
        self.assertEqual(soon.proposal_count, 0)
        self.assertEqual(self.proposal(self.kettle), kettle)

        later = self.Run._run_job("cron", end=END + timedelta(days=8))  # the dismissal is before this window
        self.assertEqual(later.proposal_count, 1)
        self.assertNotEqual(self.proposal(self.kettle), kettle)
        self.assertEqual(self.proposal(self.kettle).state, "draft")

    def test_access_per_group(self):
        self.Run._run_job("cron", end=END)
        kettle = self.proposal(self.kettle)

        self.assertEqual(self.Proposal.with_user(self.manager).search_count([]), 3)
        with self.assertRaises(AccessError):
            self.approve(kettle, user=self.manager)
        with self.assertRaises(AccessError):
            self.Proposal.with_user(self.employee).search([])
        with self.assertRaises(AccessError):
            self.Proposal.with_user(self.buyer).create(
                {
                    "product_tmpl_id": self.kettle.id,
                    "product_id": self.kettle.product_variant_id.id,
                    "partner_id": self.vendor_a.id,
                    "product_qty": 1,
                }
            )
