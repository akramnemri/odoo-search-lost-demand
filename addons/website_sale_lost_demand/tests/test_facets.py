"""Filters with counts on the results page (Task 9.2, FR5), on real shop pages with a fake Elasticsearch
client (test_shop_search.py). The counts themselves are Elasticsearch's work: the request is checked by
tools/tests/test_module_facets.py."""

import html

from odoo.tests import tagged

from .test_shop_search import WORD, ShopSearchCommon


def bucket(**values):
    return {"doc_count": 2, **values}


@tagged("post_install", "-at_install")
class TestFacets(ShopSearchCommon):
    def setUp(self):
        super().setUp()
        (self.alpha | self.beta).brand = "Zqx 100% Brand"
        self.gamma.brand = "Zqx 100X Brand"
        self.rank(self.alpha, self.beta, self.gamma)
        name = {"hits": {"hits": [{"_source": {"brand": "Zqx 100% Brand"}}]}}
        self.client.facets = {
            "brand": {"values": {"buckets": [bucket(key="zqx 100% brand", name=name)]}},
            "category": {"values": {"buckets": [bucket(key=self.lamps.id), bucket(key=999999999)]}},
            "price": {"values": {"buckets": [bucket(**{"from": 10.0, "to": 25.0}), bucket(to=10.0)]}},
            "stock": {"values": {"doc_count": 3}},
        }

    def bar(self, response):
        page = html.unescape(response.text)
        start = page.find('id="lost_demand_facets"')
        return page[start : page.find("<section", start)] if start >= 0 else ""

    def test_the_bar_shows_the_counts_and_keeps_the_search(self):
        bar = self.bar(self.shop(WORD))

        self.assertIn("Zqx 100% Brand", bar)
        self.assertIn(f"search={WORD}", bar)
        self.assertIn("brand=zqx+100%25+brand", bar)
        self.assertIn("in_stock=1", bar)
        self.assertIn("max_price=24.99", bar)
        self.assertIn(f"/shop/category/zqx-lamps-{self.lamps.id}?", bar)
        self.assertNotIn("999999999", bar)  # a category deleted since the last sync

    def test_chosen_filters_reach_elasticsearch_and_odoo_checks_the_brand(self):
        response = self.shop(WORD, brand="Zqx 100% Brand", in_stock="1", min_price="5")

        chosen = self.client.requests[-1]["post_filter"]["bool"]["filter"]
        self.assertIn({"term": {"brand.kw": "zqx 100% brand"}}, chosen)
        self.assertIn({"term": {"in_stock": True}}, chosen)
        self.assertIn({"range": {"price": {"gte": 5.0}}}, chosen)
        # gamma's brand differs; "%" of the filter is a character, not a wildcard
        self.assertEqual(self.shown(response), [self.alpha.id, self.beta.id])
        self.assertIn("All brands", self.bar(response))

    def test_odoo_applies_the_filters_when_elasticsearch_is_down(self):
        self.client.down = True
        self.beta.is_storable = True  # nothing on hand

        response = self.shop(WORD, brand="Zqx 100% Brand", in_stock="1")

        self.assertEqual(self.shown(response), [self.alpha.id])
        self.assertEqual(self.bar(response), "")

    def test_no_bar_without_a_search(self):
        self.assertEqual(self.bar(self.url_open("/shop")), "")
