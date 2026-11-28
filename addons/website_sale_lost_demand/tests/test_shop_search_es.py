"""Shop search queries against the running Elasticsearch (tag `es`): `uv run shop test module --es`.

Builds the test alias `shop-products-test` (never the shop's `shop-products`) with the real rebuild, then
sends the engines' real queries through `search_template_ids()`: stemming, typo tolerance, the published
filter and the in-stock rule. Only test indices are deleted, at the start and end of each test.
"""

import os

from odoo.tests import TransactionCase, tagged

from ..models import res_config_settings as settings_module
from ..services.config import load_config
from ..services.es_client import EsClient
from ..services.query_builder import ES_PLAIN, ES_TUNED, ES_TUNED_STOCK, SearchFilters
from ..services.shop_search import search_template_ids
from .test_product_index_es import TEST_NAMES, drop_test_resources


@tagged("post_install", "-at_install", "es")
class TestShopSearchOnTheRealCluster(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = EsClient(load_config(os.environ))
        cls.client = cls.service.admin_client(timeout=30)
        Product = cls.env["product.template"]
        # Sold out (stock-tracked, nothing on hand) but the most relevant for "zqxes bedspread" (shortest).
        cls.sold_out = Product.create(
            {"name": "Zqxes bedspread", "type": "consu", "is_storable": True, "is_published": True}
        )
        # In stock: a product without stock tracking is never sold out.
        cls.in_stock = Product.create(
            {
                "name": "Zqxes bedspread velvet quilted king size",
                "type": "consu",
                "is_published": True,
                "default_code": "XJV-5531",
            }
        )
        cls.hidden = Product.create(
            {"name": "Zqxes bedspread hidden", "type": "consu", "is_published": False}
        )
        cls.website = cls.env["website"].get_current_website()
        # Task 3.6: made-up words, so no other product of the test database matches them.
        cls.sneaker = Product.create(
            {"name": "Zqxes running zqxsneaker", "type": "consu", "is_published": True}
        )
        cls.pc = Product.create({"name": "Zqxes zqxpc gaming tower", "type": "consu", "is_published": True})
        cls.laptop = Product.create(
            {"name": "Zqxes zqxlaptop thin 14 inch", "type": "consu", "is_published": True}
        )

    def setUp(self):
        super().setUp()
        self._drop_test_indices()
        self.addCleanup(self._drop_test_indices)
        self.patch(settings_module, "get_es_service", lambda: self.service)
        with self.enter_registry_test_mode():
            self.env["lost_demand.product.index"]._rebuild(names=TEST_NAMES)

    @classmethod
    def _drop_test_indices(cls):
        drop_test_resources(cls.client)

    def search(self, engine, text, size=100):
        filters = SearchFilters(website_id=self.website.id)
        hits = search_template_ids(self.service, TEST_NAMES.alias, engine, text, filters, size)
        self.assertIsInstance(hits.took_ms, int)
        ours = (self.sold_out.id, self.in_stock.id, self.hidden.id)
        return [template_id for template_id in hits.ids if template_id in ours]

    def test_published_filter_and_stemming(self):
        found = self.search(ES_TUNED, "bedspreads")

        self.assertEqual(set(found), {self.sold_out.id, self.in_stock.id})  # plural matched, hidden left out

    def test_typo_tolerance_of_the_tuned_engine_only(self):
        self.assertEqual(set(self.search(ES_TUNED, "bedsperad")), {self.sold_out.id, self.in_stock.id})
        self.assertEqual(self.search(ES_PLAIN, "bedsperad"), [])  # out of the box: no fuzziness

    def test_in_stock_rule_puts_sold_out_products_last(self):
        self.assertEqual(self.search(ES_TUNED, "zqxes bedspread"), [self.sold_out.id, self.in_stock.id])
        self.assertEqual(self.search(ES_TUNED_STOCK, "zqxes bedspread"), [self.in_stock.id, self.sold_out.id])

    def test_stock_rule_applies_after_the_cut(self):
        """Option A (manual test, 2026-11-20): with room for one hit, the most relevant product is kept even
        though it is sold out and a weaker in-stock match exists."""
        self.assertEqual(self.search(ES_TUNED_STOCK, "zqxes bedspread", size=1), [self.sold_out.id])

    def test_internal_reference_finds_the_product(self):
        """TUNED_V1 (Task 3.5): a query equal to a product's internal reference finds it, case-insensitively,
        like Odoo's own search does; the words-only v0 query finds nothing."""
        from ..services import query_builder

        self.assertEqual(self.search(ES_TUNED, "xjv-5531"), [self.in_stock.id])
        filters = SearchFilters(website_id=self.website.id)
        body = query_builder.build_search(ES_TUNED, "xjv-5531", filters, 10, tuned=query_builder.TUNED_V0)
        hits = self.client.search(index=TEST_NAMES.alias, body=body).body["hits"]["hits"]
        self.assertNotIn(str(self.in_stock.id), [hit["_id"] for hit in hits])

    # --- synonyms (Task 3.6) ---

    def search_among(self, text, products, engine=ES_TUNED):
        filters = SearchFilters(website_id=self.website.id)
        rules = self.env["lost_demand.synonym"]._active_rules()
        hits = search_template_ids(self.service, TEST_NAMES.alias, engine, text, filters, 1000, rules)
        return [template_id for template_id in hits.ids if template_id in products.ids]

    def add_synonym(self, terms):
        Synonym = self.env["lost_demand.synonym"]
        Synonym.create({"terms": terms})
        state = Synonym._sync_to_search(names=TEST_NAMES)
        self.assertTrue(state.startswith("in sync"), state)

    def test_a_new_synonym_works_without_reindexing(self):
        self.assertEqual(self.search_among("zqxtrainers", self.sneaker), [])

        # The product says "zqxsneaker": the plural in the rule reaches it through the forms Odoo adds.
        self.add_synonym("zqxsneakers, zqxtrainers")

        self.assertEqual(self.search_among("zqxtrainers", self.sneaker), [self.sneaker.id])
        self.assertEqual(self.search_among("zqxtrainer", self.sneaker), [self.sneaker.id])

    def test_typed_words_rank_before_synonym_matches(self):
        """The supervisor's example: with a rule "laptop, pc", a search for "laptop" lists laptops before pcs
        and a search for "pc" lists pcs before laptops (ADR-021)."""
        self.add_synonym("zqxlaptop, zqxpc")
        both = self.pc | self.laptop

        self.assertEqual(self.search_among("zqxlaptop", both), [self.laptop.id, self.pc.id])
        self.assertEqual(self.search_among("zqxpc", both), [self.pc.id, self.laptop.id])

    def test_every_term_of_every_rule_ranks_typed_then_synonym_then_the_rest(self):
        """Not only "trainers": for each word of each active rule, the product named with it precedes the one
        named with its synonym, which comes before one that only shares the stem or a near spelling."""
        Product = self.env["product.template"]
        rules = self.env["lost_demand.synonym"]._active_rules()
        made = {}
        for term in {term for rule in rules for term in [*rule.terms, *rule.targets]}:
            # A long name: the length penalty works against the product that must come first.
            made[term] = Product.create(
                {
                    "name": f"Zqxtier premium quality large {term} of the year",
                    "type": "consu",
                    "is_published": True,
                }
            )
        # Short names that only collide through the stemmer or a near spelling ("trainers" and "train").
        decoys = Product.browse()
        for name in (
            "Train",
            "Training train",
            "Tapping",
            "Touch",
            "Couched",
            "Hoods",
            "Panting",
        ):
            decoys |= Product.create({"name": name, "type": "consu", "is_published": True})
        with self.enter_registry_test_mode():
            self.env["lost_demand.product.index"]._rebuild(names=TEST_NAMES)
        self.env["lost_demand.synonym"]._sync_to_search(names=TEST_NAMES)

        checked = 0
        for rule in rules:
            for term in rule.terms:
                related = [made[word].id for word in {*rule.terms, *rule.targets} - {term}]
                pool = Product.browse([made[term].id, *related]) | decoys
                found = self.search_among(term, pool)
                with self.subTest(term=term):
                    self.assertEqual(found[0], made[term].id)
                    self.assertEqual(set(found[1 : 1 + len(related)]), set(related))
                checked += 1
        self.assertGreaterEqual(checked, 40)

    def test_the_other_words_of_a_search_still_count(self):
        both = self.env["product.template"]
        for name in ("Zqxstand for zqxtele screens", "Zqxtv remote", "Zqxtv cable"):
            both |= both.create({"name": name, "type": "consu", "is_published": True})
        with self.enter_registry_test_mode():
            self.env["lost_demand.product.index"]._rebuild(names=TEST_NAMES)
        self.add_synonym("zqxtv, zqxtele")

        self.assertEqual(self.search_among("zqxtv zqxstand", both)[0], both[0].id)
