"""The "customers asked for" list (Tasks 6.3b and 9.3): made by the lost-demand job for the queries that found
nothing useful and the out-of-stock products without a vendor; marked handled, ignored or reopened by buyers.
Buttons are called through `call_kw`, as the web client does.

Elasticsearch is the fake client of test_lost_demand_detector.py: the zero-result query "teapot" (3 searches,
2 sessions), and each product given with that many add-to-cart events (score 5 each).
"""

from datetime import timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from ..models import res_config_settings as settings_module
from .fake_es import FakeEsService
from .test_lost_demand_detector import END
from .test_lost_demand_job import SwitchableClient


@tagged("post_install", "-at_install")
class TestAskedFor(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        vendor = cls.env["res.partner"].create({"name": "Zqa vendor"})

        def product(name, with_vendor):
            values = {"name": name, "type": "consu", "is_storable": True, "sale_ok": True}
            if with_vendor:
                values["seller_ids"] = [(0, 0, {"partner_id": vendor.id, "min_qty": 1.0, "price": 4.0})]
            return cls.env["product.template"].create(values)

        cls.kettle = product("Zqa kettle", with_vendor=True)
        cls.orphan = product("Zqa orphan", with_vendor=False)
        cls.Run = cls.env["lost_demand.run"]
        cls.AskedFor = cls.env["lost_demand.asked_for"]
        cls.buyer = new_test_user(
            cls.env, login="zqa_buyer", groups="base.group_user,purchase.group_purchase_user"
        )
        cls.manager = new_test_user(
            cls.env, login="zqa_manager", groups="website_sale_lost_demand.group_lost_demand_manager"
        )
        cls.employee = new_test_user(cls.env, login="zqa_employee", groups="base.group_user")

    def setUp(self):
        super().setUp()
        # start from empty tables, whatever a development database or an earlier run left
        for model in (
            "lost_demand.asked_for",
            "lost_demand.proposal",
            "lost_demand.signal",
            "lost_demand.run",
        ):
            self.env[model].search([]).unlink()
        self.client = SwitchableClient({self.kettle.id: 3, self.orphan.id: 3})
        patcher = patch.object(
            settings_module, "get_es_service", return_value=FakeEsService(cluster=self.client)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def entry(self, kind, key):
        return self.AskedFor.search([("kind", "=", kind), ("key", "=", str(key))])

    def call(self, method, entries, user=None):
        return call_kw(self.AskedFor.with_user(user or self.buyer), method, [entries.ids], {})

    def handle(self, entries, action, note=False, user=None):
        wizard = (
            self.env["lost_demand.asked_for.handle"]
            .with_user(user or self.buyer)
            .create({"entry_ids": [(6, 0, entries.ids)], "action_taken": action, "note": note})
        )
        wizard.action_handle()

    def test_the_job_lists_failed_queries_and_vendorless_products(self):
        run = self.Run._run_job("cron", end=END)

        self.assertEqual((run.proposal_count, run.no_vendor_count), (1, 1))
        self.assertEqual((run.asked_for_count, run.asked_for_reopened_count), (2, 0))
        self.assertEqual(self.AskedFor.search_count([]), 2)
        teapot = self.entry("query", "teapot")
        self.assertEqual(
            (teapot.state, teapot.detected, teapot.value, teapot.sessions, teapot.trend, teapot.label),
            ("new", True, 3.0, 2, "flat", "teapot"),  # the fake answers the previous window alike
        )
        self.assertEqual(teapot.signal_ids.mapped("kind"), ["zero_result_query"])
        self.assertEqual(
            (teapot.previous_value, teapot.trend), (teapot.signal_ids.previous_value, teapot.signal_ids.trend)
        )
        self.assertEqual((teapot.first_run_id, teapot.last_run_id), (run, run))
        orphan = self.entry("product", self.orphan.id)
        self.assertEqual((orphan.product_tmpl_id, orphan.label), (self.orphan, self.orphan.display_name))
        self.assertEqual(orphan.signal_ids.key, str(self.orphan.id))
        self.assertFalse(self.entry("product", self.kettle.id))  # a vendor: a proposal, no entry

    def test_the_same_window_twice_gives_the_same_entries(self):
        self.Run._run_job("cron", end=END)
        before = {(e.kind, e.key): (e.id, e.value, e.state) for e in self.AskedFor.search([])}

        again = self.Run._run_job("cron", end=END)
        after = {(e.kind, e.key): (e.id, e.value, e.state) for e in self.AskedFor.search([])}
        self.assertEqual(after, before)
        self.assertEqual((again.asked_for_count, again.asked_for_reopened_count), (0, 0))

    def test_one_entry_per_query_for_both_query_kinds(self):
        run = self.Run.create({"trigger": "manual"})
        moment = END - timedelta(hours=1)

        def signal(kind, value, previous, sessions):
            return {
                "kind": kind,
                "key": "red kettle",
                "value": value,
                "previous_value": previous,
                "sessions": sessions,
                "trend": "flat",
                "first_seen": moment,
                "last_seen": moment,
                "details": {},
            }

        detection = {
            "window": {"start": END - timedelta(days=7), "end": END},
            "settings": {"trend_band": 0.2},
            "signals": [signal("zero_result_query", 3.0, 2.0, 2), signal("unsatisfied_query", 4.0, 3.0, 3)],
        }
        counts = self.AskedFor._upsert(run, detection, [])

        self.assertEqual(counts, {"created": 1, "reopened": 0})
        entry = self.entry("query", "red kettle")
        # failed searches add up; shoppers do not (the same shopper may be in both signals)
        self.assertEqual(
            (entry.value, entry.previous_value, entry.sessions, entry.trend), (7.0, 5.0, 3, "up")
        )

    def test_mark_handled_needs_what_was_done(self):
        self.Run._run_job("cron", end=END)
        teapot = self.entry("query", "teapot")

        with self.assertRaises(UserError):
            self.handle(teapot, "other")  # "Other" needs a note
        form = Form(self.env["lost_demand.asked_for.handle"].with_context(default_entry_ids=teapot.ids))
        form.action_taken = "other"
        with self.assertRaises(AssertionError):  # the view requires the note too
            form.save()
        self.handle(teapot, "synonym")
        self.assertEqual(
            (teapot.state, teapot.action_taken, teapot.decided_by), ("handled", "synonym", self.buyer)
        )
        with self.assertRaises(UserError):
            self.call("action_open_handle", teapot)  # only new entries

    def test_ignore_is_final_and_reopen_only_from_handled(self):
        self.Run._run_job("cron", end=END)
        teapot = self.entry("query", "teapot")
        orphan = self.entry("product", self.orphan.id)

        self.call("action_ignore", teapot)
        self.assertEqual(teapot.state, "ignored")
        for method in ("action_reopen", "action_ignore", "action_open_handle"):
            with self.assertRaises(UserError):
                self.call(method, teapot)
        later = self.Run._run_job("cron", end=END + timedelta(days=8))  # detected again: stays ignored
        self.assertEqual((teapot.state, later.asked_for_reopened_count), ("ignored", 0))

        self.handle(orphan, "created")
        self.call("action_reopen", orphan)
        self.assertEqual(orphan.state, "new")

    def test_a_handled_entry_comes_back_only_with_newer_demand(self):
        self.Run._run_job("cron", end=END)
        teapot = self.entry("query", "teapot")
        self.handle(teapot, "synonym")
        teapot.decided_on = (END - timedelta(minutes=30)).replace(tzinfo=None)  # Odoo stores naive UTC

        soon = self.Run._run_job(
            "cron", end=END + timedelta(hours=1)
        )  # its window starts before the handling
        self.assertEqual((teapot.state, soon.asked_for_reopened_count), ("handled", 0))

        later = self.Run._run_job("cron", end=END + timedelta(days=8))  # handled before this window
        self.assertEqual((teapot.state, teapot.reopened_count, later.asked_for_reopened_count), ("new", 1, 1))
        self.assertEqual(teapot.action_taken, "synonym")  # what was done last time stays visible

    def test_an_entry_not_detected_keeps_its_values(self):
        self.Run._run_job("cron", end=END)
        self.client.teapot = False

        self.Run._run_job("cron", end=END + timedelta(days=8))
        teapot = self.entry("query", "teapot")
        self.assertEqual((teapot.state, teapot.detected, teapot.value), ("new", False, 3.0))

    def test_access_per_group(self):
        self.Run._run_job("cron", end=END)
        teapot = self.entry("query", "teapot")

        self.assertEqual(self.AskedFor.with_user(self.manager).search_count([]), 2)
        with self.assertRaises(AccessError):
            self.call("action_ignore", teapot, user=self.manager)
        with self.assertRaises(AccessError):
            self.AskedFor.with_user(self.employee).search([])
        with self.assertRaises(AccessError):
            self.AskedFor.with_user(self.buyer).create({"kind": "query", "key": "by hand"})
        with self.assertRaises(AccessError):
            teapot.with_user(self.buyer).unlink()

    # --- candidates and direct actions (Task 9.3) ---

    def with_candidate(self, **values):
        product = self.env["product.template"].create(
            {"name": "Zqa teapot", "type": "consu", "sale_ok": True, "is_published": False, **values}
        )
        self.client.catalog = [product.id]
        self.Run._run_job("cron", end=END)
        return product, self.entry("query", "teapot")

    def test_the_job_finds_products_of_the_full_catalog(self):
        product, teapot = self.with_candidate()

        self.assertEqual(teapot.candidate_ids, product)
        self.assertEqual((teapot.candidate_count, teapot.unpublished_candidate_count), (1, 1))
        product.is_published = True
        self.assertEqual(teapot.unpublished_candidate_count, 0)
        self.assertFalse(self.entry("product", self.orphan.id).candidate_ids)

    def test_the_lookup_includes_unpublished_products(self):
        asked = []
        search = self.client.search
        self.client.search = lambda index, body: asked.append((index, body)) or search(index, body)
        self.Run._run_job("cron", end=END)

        body = next(body for index, body in asked if index == "shop-products")
        self.assertNotIn({"term": {"published": True}}, body["query"]["bool"]["filter"])

    def test_find_products_on_demand_and_during_an_outage(self):
        self.Run._run_job("cron", end=END)
        teapot = self.entry("query", "teapot")
        self.client.catalog = [self.kettle.id]
        self.call("action_find_candidates", teapot)
        self.assertEqual(teapot.candidate_ids, self.kettle)

        self.client.down = True
        with self.assertRaises(UserError):
            self.call("action_find_candidates", teapot)
        self.assertEqual(teapot.candidate_ids, self.kettle)  # the last answer stays

    def test_publishing_a_candidate_handles_the_entry(self):
        product, teapot = self.with_candidate()
        product_manager = new_test_user(
            self.env,
            login="zqa_products",
            groups="base.group_user,purchase.group_purchase_user,product.group_product_manager,"
            "website.group_website_restricted_editor",
        )
        candidate = product.with_user(product_manager).with_context(lost_demand_asked_for_id=teapot.id)
        candidate.action_lost_demand_publish()

        self.assertTrue(product.is_published)
        self.assertEqual((teapot.state, teapot.action_taken), ("handled", "published"))
        self.assertEqual(teapot.decided_by, product_manager)

    def test_a_buyer_without_product_rights_cannot_publish(self):
        product, teapot = self.with_candidate()
        with self.assertRaises(AccessError):
            product.with_user(self.buyer).with_context(
                lost_demand_asked_for_id=teapot.id
            ).action_lost_demand_publish()
        self.assertEqual(teapot.state, "new")

    def test_saving_the_synonym_or_the_product_handles_the_entry(self):
        self.Run._run_job("cron", end=END)
        teapot = self.entry("query", "teapot")

        action = teapot.action_add_synonym()
        self.assertEqual((action["res_model"], teapot.state), ("lost_demand.synonym", "new"))
        form = Form(self.env["lost_demand.synonym"].with_context(**action["context"]))
        self.assertEqual(form.terms, "teapot")
        form.terms = "teapot, zqxkettle"
        form.save()
        self.assertEqual((teapot.state, teapot.action_taken), ("handled", "synonym"))
        self.assertEqual(teapot.note, "teapot, zqxkettle")

        teapot.action_reopen()
        action = teapot.action_create_product()
        product = self.env["product.template"].with_context(**action["context"]).create({"name": "Teapot"})
        self.assertEqual((teapot.state, teapot.action_taken), ("handled", "created"))
        self.assertEqual(teapot.note, product.display_name)

    def test_other_synonyms_and_products_change_no_entry(self):
        self.Run._run_job("cron", end=END)
        self.env["lost_demand.synonym"].create({"terms": "zqxone, zqxtwo"})
        self.env["product.template"].create({"name": "Zqa other"})
        self.assertEqual(self.entry("query", "teapot").state, "new")
