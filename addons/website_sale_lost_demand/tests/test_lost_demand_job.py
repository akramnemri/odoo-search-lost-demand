"""The lost-demand job (Task 6.2): runs and signals stored in Odoo, one run at a time.

Elasticsearch is the fake client of test_lost_demand_detector.py (fixed buckets: query "teapot", and the
demand of the products given). The window ends at END or later; the fake's events are all one hour before END.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw
from odoo.sql_db import db_connect
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models import res_config_settings as settings_module
from ..models.lost_demand_run import LOCK_PARAMETER, JobAlreadyRunning
from .fake_es import FakeEsService
from .test_lost_demand_detector import END, FakeDetectionClient


class SwitchableClient(FakeDetectionClient):
    """The detector's fake, where the zero-result query "teapot" can disappear."""

    def __init__(self, demand):
        super().__init__(demand)
        self.teapot = True

    def search(self, index, body):
        response = super().search(index, body)
        if not self.teapot and "aggregations" in response:
            buckets = response["aggregations"]["g"]["buckets"]
            response["aggregations"]["g"]["buckets"] = [b for b in buckets if b["key"].get("q") != "teapot"]
        return response


@tagged("post_install", "-at_install")
class TestLostDemandJob(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sold_out = cls.env["product.template"].create(
            {"name": "Zqj sold out", "type": "consu", "is_storable": True, "sale_ok": True}
        )
        cls.Run = cls.env["lost_demand.run"]
        cls.Signal = cls.env["lost_demand.signal"]
        cls.buyer = new_test_user(
            cls.env, login="zqj_buyer", groups="base.group_user,purchase.group_purchase_user"
        )
        cls.manager = new_test_user(
            cls.env, login="zqj_manager", groups="website_sale_lost_demand.group_lost_demand_manager"
        )
        cls.employee = new_test_user(cls.env, login="zqj_employee", groups="base.group_user")

    def setUp(self):
        super().setUp()
        # the development server's cron thread also runs this module's crons on the test database (Odoo's cron
        # database list ignores dbfilter), so a real run may already be stored: start from empty tables
        for model in ("lost_demand.proposal", "lost_demand.signal", "lost_demand.run"):
            self.env[model].search([]).unlink()
        self.client = SwitchableClient({self.sold_out.id: 3})
        patcher = patch.object(
            settings_module, "get_es_service", return_value=FakeEsService(cluster=self.client)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def stored(self):
        return {
            (signal.kind, signal.key): (
                signal.state,
                signal.detected,
                signal.value,
                signal.sessions,
                signal.trend,
            )
            for signal in self.Signal.search([])
        }

    def test_a_run_stores_its_window_and_signals(self):
        run = self.Run._run_job("manual", end=END)

        self.assertEqual(
            (run.state, run.trigger, run.signal_count, run.created_count), ("done", "manual", 2, 2)
        )
        self.assertEqual(run.window_end, END.replace(tzinfo=None))
        self.assertEqual(run.window_end - run.window_start, timedelta(days=7))
        self.assertEqual(run.settings["window_days"], 7)
        self.assertIn("search_pages", run.scanned)
        self.assertEqual(
            self.stored(),
            {
                ("zero_result_query", "teapot"): ("active", True, 3.0, 2, "flat"),
                ("out_of_stock_demand", str(self.sold_out.id)): ("active", True, 15.0, 2, "flat"),
            },
        )
        product_signal = self.Signal.search([("kind", "=", "out_of_stock_demand")])
        self.assertEqual(product_signal.product_tmpl_id, self.sold_out)
        self.assertEqual(product_signal.label, "Zqj sold out")
        self.assertEqual((product_signal.first_run_id, product_signal.last_run_id), (run, run))

    def test_the_same_window_twice_gives_the_same_records(self):
        first = self.Run._run_job("cron", end=END)
        before = self.stored()
        ids = self.Signal.search([]).ids

        second = self.Run._run_job("cron", end=END)

        self.assertEqual(self.stored(), before)
        self.assertEqual(self.Signal.search([]).ids, ids)
        self.assertEqual((second.signal_count, second.created_count, second.resolved_count), (2, 0, 0))
        self.assertEqual(self.Signal.search([], limit=1).first_run_id, first)

    def test_a_parallel_run_is_refused(self):
        lock = self.env["ir.config_parameter"].sudo().search([("key", "=", LOCK_PARAMETER)])
        self.assertTrue(lock, "the lock row comes with the module's data")
        other = db_connect(self.env.cr.dbname).cursor()  # another connection: a run in progress elsewhere
        try:
            other.execute("SELECT id FROM ir_config_parameter WHERE key = %s FOR UPDATE", [LOCK_PARAMETER])
            with self.assertRaises(JobAlreadyRunning):
                self.Run._run_job("cron", end=END)
            with self.assertRaises(UserError):
                self.Run.with_user(self.manager).action_run_now()
            with self.assertLogs("odoo.addons.website_sale_lost_demand.models.lost_demand_run", "INFO"):
                self.Run._cron_detect()
        finally:
            other.rollback()
            other.close()
        self.assertFalse(self.Run.search([]))
        self.assertFalse(self.Signal.search([]))

    def test_a_signal_resolves_after_a_full_window_without_it(self):
        self.Run._run_job("cron", end=END)
        self.client.teapot = False
        key = ("zero_result_query", "teapot")

        same_window = self.Run._run_job("cron", end=END)  # gone, but its events are inside this window
        self.assertEqual(self.stored()[key][:3], ("active", False, 3.0))
        self.assertEqual(same_window.resolved_count, 0)

        later = self.Run._run_job("cron", end=END + timedelta(days=8))  # its last event is before the window
        self.assertEqual(self.stored()[key][:2], ("resolved", False))
        self.assertEqual(later.resolved_count, 1)
        signal = self.Signal.search([("key", "=", "teapot")])
        self.assertEqual(signal.resolved_date, later.window_end)
        self.assertEqual(self.stored()[("out_of_stock_demand", str(self.sold_out.id))][0], "active")

        self.client.teapot = True
        back = self.Run._run_job("cron", end=END + timedelta(days=9))
        self.assertEqual(self.stored()[key][:2], ("active", True))
        self.assertEqual((back.reactivated_count, back.created_count), (1, 0))
        self.assertFalse(signal.resolved_date)

    def test_elasticsearch_down_gives_a_failed_run_and_keeps_the_signals(self):
        self.Run._run_job("cron", end=END)
        before = self.stored()
        self.client.down = True

        run = self.Run._run_job("cron", end=END + timedelta(days=30))

        self.assertEqual(run.state, "failed")
        self.assertIn("connection refused", run.error)
        self.assertEqual(self.stored(), before)

    def test_access_per_group(self):
        self.Run._run_job("cron", end=END)

        signals = self.Signal.with_user(self.buyer).search([])
        self.assertEqual(len(signals), 2)
        signals.mapped("label")
        with self.assertRaises(AccessError):
            signals.write({"value": 0})
        with self.assertRaises(AccessError):
            self.Run.with_user(self.buyer).action_run_now()

        self.assertEqual(len(self.Signal.with_user(self.manager).search([])), 2)
        # as the web client's list button does: call_kw with the selected IDs (none) as the first argument
        action = call_kw(self.Run.with_user(self.manager), "action_run_now", [[]], {})
        run = self.Run.browse(action["res_id"])
        self.assertEqual((run.trigger, run.state, run.create_uid), ("manual", "done", self.manager))
        with self.assertRaises(AccessError):
            self.Signal.with_user(self.manager).create({"kind": "zero_result_query", "key": "x"})

        with self.assertRaises(AccessError):
            self.Signal.with_user(self.employee).search([])
        with self.assertRaises(AccessError):
            self.Run.with_user(self.employee).search([])
