"""The search bar (Task 9.1, FR4) on the real route `/website/snippet/autocomplete`, with a fake Elasticsearch
client behind a real `EsClient`; and the hourly job of the popular searches."""

import threading
from unittest.mock import MagicMock, patch

from odoo.tests import HttpCase, TransactionCase, tagged

from ..controllers import main as controller
from ..models import res_config_settings as settings_module
from ..services.es_client import EsClient
from .fake_es import FakeEsError, FakeEsService, FakeSearchClient
from .test_shop_search import config

OPTIONS = {"displayImage": True, "displayDescription": False, "displayExtraLink": True, "displayDetail": True}


@tagged("post_install", "-at_install")
class TestSearchBar(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def product(name, **values):
            return cls.env["product.template"].create(
                {"name": name, "type": "consu", "sale_ok": True, "is_published": True, **values}
            )

        cls.alpha = product("Zqxlamp alpha")
        cls.beta = product("Zqxlamp beta")
        cls.hidden = product("Zqxlamp hidden", is_published=False)

    def setUp(self):
        super().setUp()
        self.client = FakeSearchClient()
        self.service = EsClient(config(), client=self.client, errors=(FakeEsError,))
        self.patch(controller, "es_service", lambda: self.service)

    def suggest(self, term, search_type="products", limit=5, **options):
        return self.make_jsonrpc_request(
            "/website/snippet/autocomplete",
            {
                "search_type": search_type,
                "term": term,
                "order": "name asc",
                "limit": limit,
                "max_nb_chars": 50,
                "options": {**OPTIONS, **options},
            },
        )

    @staticmethod
    def links(answer):
        return [row["website_url"] for row in answer["results"]]

    def test_products_come_in_elasticsearch_order_even_for_a_typo(self):
        self.client.ranked = [self.beta.id, self.alpha.id]

        answer = self.suggest("zqxlmap")  # Odoo's own suggestions find nothing for this

        self.assertEqual(len(answer["results"]), 2)
        self.assertIn(f"-{self.beta.id}", self.links(answer)[0])
        self.assertIn(f"-{self.alpha.id}", self.links(answer)[1])
        self.assertEqual(answer["results_count"], 2)
        self.assertTrue(answer["results"][0]["detail"])  # Odoo still renders the price

    def test_popular_searches_come_first_and_link_to_the_search(self):
        self.client.popular = ["zqxlamp for desk"]
        self.client.ranked = [self.alpha.id]

        answer = self.suggest("zqxl")

        self.assertEqual(self.links(answer)[0], "/shop?search=zqxlamp+for+desk")
        self.assertEqual(answer["results"][0]["name"], "zqxlamp for desk")
        self.assertEqual(len(answer["results"]), 2)

    def test_the_number_of_rows_never_exceeds_the_limit(self):
        self.client.popular = ["zqxlamp one", "zqxlamp two"]
        self.client.ranked = [self.alpha.id, self.beta.id]

        answer = self.suggest("zqxl", limit=3)

        self.assertEqual(len(answer["results"]), 3)
        self.assertEqual(answer["results_count"], 4)  # more than shown: the "All results" link appears

    def test_a_popular_search_is_escaped(self):
        self.client.popular = ["zqx <b>bold</b>"]

        answer = self.suggest("zqx")

        self.assertNotIn("<b>", answer["results"][0]["name"])

    def test_an_unpublished_product_is_never_suggested(self):
        self.client.ranked = [self.hidden.id, self.alpha.id]

        answer = self.suggest("zqxlamp")

        self.assertEqual(len(answer["results"]), 1)
        self.assertIn(f"-{self.alpha.id}", self.links(answer)[0])

    def test_odoo_suggests_when_elasticsearch_is_down_or_slow(self):
        self.client.down = True
        self.assertEqual(len(self.suggest("zqxlamp")["results"]), 2)

        self.client.down = False
        self.client.hang = threading.Event()
        self.addCleanup(self.client.hang.set)
        self.assertEqual(len(self.suggest("zqxlamp")["results"]), 2)

    def test_slow_suggestions_never_switch_off_the_shop_search(self):
        self.client.down = True
        for _number in range(4):
            self.suggest("zqxlamp")
        self.assertFalse(self.service.suggest_breaker.allow_request())
        self.assertTrue(self.service.breaker.allow_request())

    def test_one_letter_and_other_search_bars_stay_native(self):
        self.suggest("z")
        self.suggest("zqxlamp", search_type="pages")
        self.assertEqual(self.client.requests, [])


@tagged("post_install", "-at_install")
class TestSuggestionJob(TransactionCase):
    def run_job(self, client, serves=True):
        service = FakeEsService(cluster=client)
        with (
            patch.object(settings_module, "get_es_service", return_value=service),
            patch(
                "odoo.addons.website_sale_lost_demand.models.suggestion.serves_the_shop", return_value=serves
            ),
        ):
            self.env["lost_demand.suggestion"]._cron_refresh()

    def test_an_outage_never_raises(self):
        client = MagicMock()
        client.search.side_effect = FakeEsError("ConnectionError: connection refused")
        with self.assertLogs("odoo.addons.website_sale_lost_demand.models.suggestion", "WARNING"):
            self.run_job(client)

    def test_a_throwaway_database_does_nothing(self):
        client = MagicMock()
        self.run_job(client, serves=False)
        client.search.assert_not_called()
