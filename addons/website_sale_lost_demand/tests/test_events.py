"""Shop events (Task 4.3): search and click pages fill the outbox, the flush job empties it into the stream.

No Elasticsearch here: shop searches use a real `EsClient` around a fake low-level client (as
test_shop_search.py), and the flush job a fake `shop-events` stream (tests/fake_es.py `FakeEventStream`).
The real stream's rules are checked from the host: `uv run shop test events`
(tools/tests/test_module_events_es.py).

HttpCase requests run on a test cursor: their "commit" runs the pre-commit callbacks (the outbox rows are
written) and skips the post-commit ones (no wake-up thread in tests).
"""

import json
import re
import threading
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, tagged

from ..controllers import main as controller
from ..models import event_outbox
from ..models import res_config_settings as settings_module
from ..models.event_outbox import CRON_XMLID, LOST, WAKER, Waker, _nudge
from ..services.es_client import EsClient
from ..services.events import RUN_HEADER, TRAFFIC_HEADER
from ..services.shop_search import KEY_HEADER
from . import test_shop_search as search_tests  # a module, so its test class is not collected twice
from .fake_es import FakeEsError, FakeEsService, FakeEventStream, FakeSearchClient

SECRET = "test-event-hash-secret-0123456789"  # pragma: allowlist secret
WORD = "zqxkettle"  # a word no other product of the test database contains
_LINK = re.compile(r'href="(/shop/[^"]*?-(\d+)\?[^"]*sid=[^"]+)"')
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
SCHEMA_FIELDS = {"@timestamp", "event", "source", "traffic", "labels", "session", "search", "product"}


def outbox_events(env):
    env.cr.execute("SELECT payload FROM lost_demand_event_outbox ORDER BY id")
    return [json.loads(payload) for (payload,) in env.cr.fetchall()]


@tagged("post_install", "-at_install")
class TestShopEvents(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.category = cls.env["product.public.category"].create({"name": "Zqx Kettles"})
        cls.kettles = [
            cls.env["product.template"].create(
                {
                    "name": f"{name} {WORD}",
                    "list_price": price,
                    "type": "consu",
                    "sale_ok": True,
                    "is_published": True,
                    "default_code": f"B00ZQX{index}",
                    "brand": "Zqx",
                    "public_categ_ids": [(6, 0, cls.category.ids)],
                }
            )
            for index, (name, price) in enumerate([("Alpha", 30.0), ("Beta", 10.0), ("Gamma", 20.0)])
        ]

    def setUp(self):
        super().setUp()
        self.client = FakeSearchClient([kettle.id for kettle in self.kettles])
        service = EsClient(search_tests.config(), client=self.client, errors=(FakeEsError,))
        self.patch(controller, "es_service", lambda: service)
        self.patch(controller, "load_test_key", lambda environ: search_tests.KEY)
        self.patch(controller, "event_secret", lambda: SECRET)

    def events(self):
        return outbox_events(self.env)

    def get(self, path, status=200, **kwargs):
        response = self.url_open(path, **kwargs)
        self.assertEqual(response.status_code, status, path)
        return response

    def search(self, query=WORD, **kwargs):
        return self.get("/shop", params={"search": query}, **kwargs)

    @staticmethod
    def links(response):
        """(product ID, URL, sid, pos) of the result links, in page order."""
        found = {}  # a tile links its product several times (image, name, ...): keep the first
        for url, product_id in _LINK.findall(response.text):
            url = url.replace("&amp;", "&")
            query = parse_qs(urlsplit(url).query)
            found.setdefault(int(product_id), (int(product_id), url, query["sid"][0], int(query["pos"][0])))
        return list(found.values())

    # --- search ---

    def test_one_search_event_per_search_page(self):
        self.search()

        [event] = self.events()
        self.assertEqual(event["event"]["type"], "search")
        self.assertTrue(_UUID.fullmatch(event["event"]["id"]))
        self.assertEqual((event["source"], event["traffic"]), ("shop", "human"))
        self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", event["session"]["id"]))
        self.assertNotIn("labels", event)
        search = event["search"]
        self.assertEqual((search["query"], search["query_normalized"]), (WORD, WORD))
        self.assertEqual((search["result_count"], search["page"]), (3, 1))
        self.assertEqual((search["engine"], search["took_ms"]), ("es_tuned_stock", 3))
        self.assertNotIn("filters", search)
        self.assertLessEqual(set(event), SCHEMA_FIELDS)

    def test_result_links_carry_the_search_id_and_positions(self):
        response = self.search()

        [event] = self.events()
        links = self.links(response)
        self.assertEqual([link[0] for link in links], [kettle.id for kettle in self.kettles])
        self.assertEqual({link[2] for link in links}, {event["search"]["id"]})
        self.assertEqual([link[3] for link in links], [1, 2, 3])

    def test_positions_continue_across_pages(self):
        self.env["website"].get_current_website().shop_ppg = 2

        response = self.get("/shop/page/2", params={"search": WORD})

        [event] = self.events()
        self.assertEqual((event["search"]["page"], event["search"]["result_count"]), (2, 3))
        self.assertEqual([(link[0], link[3]) for link in self.links(response)], [(self.kettles[2].id, 3)])

    def test_category_and_price_filters_are_recorded(self):
        slug = self.env["ir.http"]._slug(self.category)
        self.get(f"/shop/category/{slug}", params={"search": WORD, "min_price": "5", "max_price": "25"})

        [event] = self.events()
        self.assertEqual(
            event["search"]["filters"], {"category_id": self.category.id, "price_min": 5.0, "price_max": 25.0}
        )

    def test_a_fallback_search_has_an_engine_and_no_took(self):
        self.client.down = True

        self.search()

        [event] = self.events()
        self.assertEqual(event["search"]["engine"], "odoo_fallback")
        self.assertNotIn("took_ms", event["search"])

    def test_browsing_without_search_text_logs_no_search(self):
        response = self.get("/shop")

        self.assertEqual(self.events(), [])
        self.assertNotIn("sid=", response.text)

    def test_a_redirect_logs_nothing(self):
        # Deprecated `category` query parameter: Odoo answers 301 (website_sale controllers/main.py l.297).
        self.get(f"/shop?search={WORD}&category={self.category.id}", status=301, allow_redirects=False)

        self.assertEqual(self.events(), [])

    def test_personal_data_in_a_query_is_masked(self):
        self.search(f"{WORD} for ann.lee@example.com call +33 6 12 34 56 78")

        [event] = self.events()
        self.assertEqual(event["search"]["query"], f"{WORD} for <email> call <phone>")
        self.assertNotIn("example", json.dumps(event))

    # --- click and product view ---

    def test_a_click_is_linked_to_its_search(self):
        product_id, url, sid, position = self.links(self.search())[1]

        self.get(url)

        search, click = self.events()
        self.assertEqual(click["event"]["type"], "click")
        self.assertEqual(click["search"], {"id": search["search"]["id"], "position": position})
        self.assertEqual((sid, position), (search["search"]["id"], 2))
        self.assertEqual(click["session"], search["session"])
        product = click["product"]
        self.assertEqual(product["id"], str(product_id))
        self.assertEqual(
            (product["ref"], product["brand"], product["category"]), ("B00ZQX1", "Zqx", "Zqx Kettles")
        )
        self.assertEqual(
            (product["price"], product["in_stock"]), (10.0, True)
        )  # not storable: always sellable

    def test_a_product_page_without_search_is_a_product_view(self):
        self.get(self.kettles[0].website_url)

        [event] = self.events()
        self.assertEqual(event["event"]["type"], "product_view")
        self.assertNotIn("search", event)
        self.assertEqual(event["product"]["id"], str(self.kettles[0].id))

    def test_invalid_sid_or_pos_is_ignored_safely(self):
        good = "0b7e7c0a-6a8e-4a6e-9a4f-3c3c1c0f5d11"
        cases = [
            {"sid": "not-a-uuid", "pos": "1"},
            {"sid": good, "pos": "0"},
            {"sid": good, "pos": "10001"},
            {"sid": good, "pos": "-1"},
            {"sid": good, "pos": "1.5"},
            {"sid": good, "pos": "abc"},
            {"sid": good.upper(), "pos": "2"},
            {"sid": good + "x" * 500, "pos": "2"},
            {"sid": good},
            {"pos": "3"},
        ]
        for params in cases:
            self.get(self.kettles[0].website_url, params=params)

        events = self.events()
        self.assertEqual([event["event"]["type"] for event in events], ["product_view"] * len(cases))

    # --- search ID on cart adds (Task 6.1a) ---

    def add(self, template, quantity=1):
        return self.make_jsonrpc_request(
            "/shop/cart/add",
            {
                "product_template_id": template.id,
                "product_id": template.product_variant_id.id,
                "quantity": quantity,
            },
        )

    def adds(self):
        return [event for event in self.events() if event["event"]["type"] == "add_to_cart"]

    def kettle(self, product_id):
        return self.env["product.template"].browse(product_id)

    def test_an_add_after_a_click_carries_the_search_id(self):
        product_id, url, sid, _position = self.links(self.search())[1]
        self.get(url)

        self.add(self.kettle(product_id), 2)

        [add] = self.adds()
        self.assertEqual(add["search"], {"id": sid})
        self.assertEqual((add["product"]["id"], add["cart"]), (str(product_id), {"quantity": 2}))

    def test_an_add_without_a_click_carries_no_search_id(self):
        self.get(self.kettles[0].website_url)  # a product_view: not reached from a search

        self.add(self.kettles[0])

        [add] = self.adds()
        self.assertNotIn("search", add)

    def test_a_click_on_another_product_is_not_carried(self):
        product_id, url, _sid, _position = self.links(self.search())[0]
        self.get(url)
        other = next(kettle for kettle in self.kettles if kettle.id != product_id)

        self.add(other)

        [add] = self.adds()
        self.assertNotIn("search", add)

    def test_the_latest_click_on_a_product_wins(self):
        first = self.links(self.search())[0]
        self.get(first[1])
        second = next(link for link in self.links(self.search()) if link[0] == first[0])
        self.get(second[1])

        self.add(self.kettle(first[0]))

        [add] = self.adds()
        self.assertNotEqual(first[2], second[2])
        self.assertEqual(add["search"], {"id": second[2]})

    def test_raising_a_quantity_on_the_cart_page_carries_no_search_id(self):
        product_id, url, _sid, _position = self.links(self.search())[0]
        self.get(url)
        self.add(self.kettle(product_id))
        self.env.invalidate_all()
        cart = self.env["sale.order"].sudo().search([("website_id", "!=", False)], order="id desc", limit=1)

        self.make_jsonrpc_request(
            "/shop/cart/update", {"line_id": cart.order_line[0].id, "quantity": 3, "product_id": None}
        )

        first, second = self.adds()
        self.assertIn("search", first)
        self.assertEqual(second["cart"], {"quantity": 2})
        self.assertNotIn("search", second)

    def test_a_session_error_never_breaks_the_product_page_or_the_cart(self):
        def broken(*_args):
            raise RuntimeError("session store broken")

        self.patch(controller.shop_events, "remember_clicked_search", broken)
        lost = LOST.total
        product_id, url, _sid, _position = self.links(self.search())[0]

        self.get(url)
        self.add(self.kettle(product_id))

        types = [event["event"]["type"] for event in self.events()]
        self.assertEqual(types, ["search", "click", "add_to_cart"])
        self.assertNotIn("search", self.adds()[0])
        self.assertEqual(LOST.total, lost)  # the click event was logged: nothing lost

    # --- the page never breaks ---

    def test_a_missing_outbox_table_never_breaks_the_page(self):
        self.patch(event_outbox, "WRITE_TABLE", "lost_demand_event_outbox_missing")
        lost = LOST.total

        response = self.search()
        self.get(self.links(response)[0][1])

        self.assertEqual(self.events(), [])
        self.assertEqual(LOST.total, lost + 2)

    def test_without_the_secret_no_event_and_plain_links(self):
        self.patch(controller, "event_secret", lambda: "")

        response = self.search()
        self.get(self.kettles[0].website_url)

        self.assertEqual(self.events(), [])
        self.assertNotIn("sid=", response.text)
        self.assertEqual(len(self.links(response)), 0)

    # --- traffic tagging ---

    def test_the_load_test_key_sets_traffic_and_run(self):
        self.search(
            headers={KEY_HEADER: search_tests.KEY, TRAFFIC_HEADER: "virtual", RUN_HEADER: "locust-20261202"}
        )
        self.search(headers={KEY_HEADER: search_tests.KEY})  # keyed without a traffic header: evaluation
        self.search(headers={KEY_HEADER: "wrong-key-0123456789", TRAFFIC_HEADER: "probe", RUN_HEADER: "x"})

        virtual, keyed, wrong = self.events()
        self.assertEqual((virtual["traffic"], virtual["labels"]), ("virtual", {"run_id": "locust-20261202"}))
        self.assertEqual(keyed["traffic"], "eval")
        self.assertEqual(wrong["traffic"], "human")
        self.assertNotIn("labels", wrong)


@tagged("post_install", "-at_install")
class TestEventFlush(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.outbox = cls.env["lost_demand.event.outbox"]

    def setUp(self):
        super().setUp()
        self.stream = FakeEventStream()
        patcher = patch.object(
            settings_module, "get_es_service", return_value=FakeEsService(cluster=self.stream)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.env.cr.execute("DELETE FROM lost_demand_event_outbox")

    def log(self, count=1):
        ids = []
        for number in range(count):
            event_id = f"00000000-0000-4000-8000-{number:012d}"
            self.outbox._log_event(
                {"event": {"id": event_id, "type": "probe"}, "search": {"query": "secret"}}
            )
            ids.append(event_id)
        self.env.cr.flush()  # runs the pre-commit callback, as the commit would
        return ids

    def waiting(self):
        self.env.cr.execute(
            "SELECT event_id, attempts, next_attempt_at FROM lost_demand_event_outbox ORDER BY id"
        )
        return self.env.cr.fetchall()

    def test_events_are_written_at_commit_and_sent_in_bulk(self):
        ids = self.log(3)
        self.assertEqual([row[0] for row in self.waiting()], ids)

        result = self.outbox._send_events()

        self.assertEqual(result["delivered"], 3)
        self.assertEqual(sorted(self.stream.events), ids)
        self.assertEqual(self.stream.calls, ["shop-events"])
        self.assertEqual(self.waiting(), [])

    def test_events_wait_while_elasticsearch_is_down_and_arrive_after(self):
        ids = self.log(2)
        self.stream.down = True

        result = self.outbox._send_events()

        self.assertIn("unreachable", result["waiting"])
        self.assertEqual([row[:2] for row in self.waiting()], [(ids[0], 0), (ids[1], 0)])

        self.stream.down = False
        self.outbox._send_events()

        self.assertEqual(sorted(self.stream.events), ids)
        self.assertEqual(self.waiting(), [])

    def test_an_event_already_stored_is_settled_not_stored_twice(self):
        [event_id] = self.log()
        self.stream.events[event_id] = {"stored": "before"}

        result = self.outbox._send_events()

        self.assertEqual((result["duplicates"], result["delivered"]), (1, 0))
        self.assertEqual(self.stream.events[event_id], {"stored": "before"})
        self.assertEqual(self.waiting(), [])

    def test_a_refused_event_is_final_and_its_reason_never_logged(self):
        [event_id] = self.log()
        self.stream.refuse[event_id] = 400

        with self.assertLogs(event_outbox.__name__, level="WARNING") as logs:
            result = self.outbox._send_events()

        self.assertEqual(result["refused"], 1)
        self.assertEqual(self.waiting(), [])
        self.assertIn("400 x", "\n".join(logs.output))
        self.assertNotIn("secret", "\n".join(logs.output))

    def test_a_busy_cluster_answer_is_retried_later(self):
        [event_id] = self.log()
        self.stream.refuse[event_id] = 429

        result = self.outbox._send_events()

        self.assertEqual(result["retry"], 1)
        [(waiting_id, attempts, next_attempt)] = self.waiting()
        self.assertEqual((waiting_id, attempts), (event_id, 1))
        self.assertGreater(next_attempt, fields.Datetime.now() + timedelta(seconds=20))
        self.assertEqual(self.outbox._send_events()["retry"], 0)  # not due yet

    def test_a_row_dated_just_ahead_of_the_clock_is_sent(self):
        """The Docker host's clock can step back ~0.9 s: a row written just before is 'in the future'."""
        [ahead, later] = self.log(2)
        self.env.cr.execute(
            "UPDATE lost_demand_event_outbox SET next_attempt_at = now() at time zone 'UTC' + "
            "CASE WHEN event_id = %s THEN interval '1 second' ELSE interval '30 seconds' END",
            [ahead],
        )

        result = self.outbox._send_events()

        self.assertEqual(result["delivered"], 1)
        self.assertEqual(sorted(self.stream.events), [ahead])
        self.assertEqual([row[0] for row in self.waiting()], [later])  # a real retry still waits

    def test_rows_older_than_the_retention_are_dropped(self):
        old, new = self.log(2)
        self.env.cr.execute(
            "UPDATE lost_demand_event_outbox SET enqueued_at = enqueued_at - interval '25 hours' "
            "WHERE event_id = %s",
            [old],
        )

        with self.assertLogs(event_outbox.__name__, level="WARNING"):
            self.assertEqual(self.outbox._drop_expired(), 1)

        self.assertEqual([row[0] for row in self.waiting()], [new])

    def test_only_the_shop_database_sends(self):
        self.log()
        with patch.dict("os.environ", {"ODOO_DB_NAME": "another_database"}):
            self.outbox._cron_send_events()

        self.assertEqual(self.stream.events, {})
        self.assertEqual(len(self.waiting()), 1)

    def test_a_failed_write_loses_the_events_but_not_the_transaction(self):
        self.patch(event_outbox, "WRITE_TABLE", "lost_demand_event_outbox_missing")
        lost = LOST.total
        partner = self.env["res.partner"].create({"name": "Still saved"})

        self.log(2)

        self.assertEqual(LOST.total, lost + 2)
        self.assertEqual(self.waiting(), [])
        self.assertTrue(partner.exists())
        self.env.cr.execute("SELECT 1")  # the transaction is still usable

    def test_a_wake_up_creates_one_trigger_only(self):
        cron = self.env.ref(CRON_XMLID)
        self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)]).unlink()

        _nudge(self.env)
        _nudge(self.env)

        # Deterministic since the trigger is dated early: before, a trigger dated in the next second than the
        # transaction's now() was not seen, and a second one was made (flaky in Task 4.6).
        triggers = self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)])
        self.assertEqual(len(triggers), 1)
        slack = timedelta(seconds=event_outbox.CLOCK_SLACK_SECONDS)
        self.assertLessEqual(triggers.call_at, fields.Datetime.now() - slack + timedelta(seconds=1))

    def test_the_waker_thread_nudges_each_database_once_per_round(self):
        waker = Waker()
        nudged = []
        done = threading.Event()

        def record(dbname):
            nudged.append(dbname)
            done.set()

        waker._nudge_database = record
        waker.wake("shop")
        waker.wake("shop")
        self.assertTrue(done.wait(timeout=5))
        self.assertIn(nudged, (["shop"], ["shop", "shop"]))  # the second wake may land after the first round
        self.assertIsNot(waker, WAKER)
