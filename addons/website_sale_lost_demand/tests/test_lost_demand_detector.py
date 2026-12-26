"""Lost-demand detection from Odoo (Task 6.1b): `lost_demand.detector` wires the service to the settings,
the event stream and Odoo's stock.

The rules themselves are tested on crafted events in tools/tests/test_lost_demand.py (pure) and
tools/tests/test_lost_demand_es.py (the running Elasticsearch). Here a fake client answers each of the
service's requests with fixed buckets, so the test checks what Odoo adds: the thresholds read from the
settings, the stream name, which products can be out of stock, and the error when Elasticsearch fails.
"""

from datetime import UTC, datetime
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..models import res_config_settings as settings_module
from ..models.lost_demand_detector import DetectionUnavailable
from .fake_es import FakeEsError, FakeEsService

END = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
MILLIS = END.timestamp() * 1000 - 3_600_000  # an hour before the end


def _types(body):
    for clause in body["query"]["bool"]["filter"]:
        if "terms" in clause and "event.type" in clause["terms"]:
            return tuple(clause["terms"]["event.type"])
    raise AssertionError("every detection request filters on event types")


class FakeDetectionClient:
    """Answers the zero-result request with one query ("teapot": 3 searches, 2 sessions) and the demand
    request with `demand` (product ID -> score made of add-to-cart only, 2 sessions); nothing else."""

    def __init__(self, demand):
        self.demand = demand
        self.catalog = []  # product IDs that answer a search of the product index (Task 9.3)
        self.indices = []
        self.down = False

    def search(self, index, body):
        if self.down:
            raise FakeEsError("ConnectionError: connection refused")
        if index == "shop-products":
            return {"hits": {"hits": [{"_id": str(number)} for number in self.catalog]}}
        self.indices.append(index)
        group = body["aggs"]["g"]
        if "after" in group["composite"]:
            return {"aggregations": {"g": {"buckets": []}}}
        times = {"sessions": {"value": 2}, "first": {"value": MILLIS}, "last": {"value": MILLIS}}
        types = _types(body)
        if types == ("search",) and {"term": {"search.result_count": 0}} in body["query"]["bool"]["filter"]:
            buckets = [{"key": {"q": "teapot"}, "doc_count": 3, **times}]
        elif types == ("product_view", "click", "add_to_cart"):
            buckets = [
                {
                    "key": {"product": str(product_id)},
                    "doc_count": adds,
                    "views": {"doc_count": 0},
                    "clicks": {"doc_count": 0},
                    "adds": {"doc_count": adds},
                    **times,
                }
                for product_id, adds in self.demand.items()
            ]
        else:
            buckets = []
        return {"aggregations": {"g": {"buckets": buckets}}}


@tagged("post_install", "-at_install")
class TestLostDemandDetector(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Template = cls.env["product.template"]
        values = {"type": "consu", "sale_ok": True, "is_published": True}
        cls.sold_out = Template.create({**values, "name": "Zqd sold out", "is_storable": True})
        cls.in_stock = Template.create({**values, "name": "Zqd in stock", "is_storable": True})
        cls.not_storable = Template.create({**values, "name": "Zqd service-like", "is_storable": False})
        stock = cls.env.ref("stock.stock_location_stock")
        cls.env["stock.quant"]._update_available_quantity(cls.in_stock.product_variant_id, stock, 4.0)
        cls.detector = cls.env["lost_demand.detector"]

    def setUp(self):
        super().setUp()
        self.client = FakeDetectionClient(
            {self.sold_out.id: 3, self.in_stock.id: 3, self.not_storable.id: 3, 999_999_999: 3}
        )
        service = FakeEsService(cluster=self.client)
        patcher = patch.object(settings_module, "get_es_service", return_value=service)
        patcher.start()
        self.addCleanup(patcher.stop)

    def signals(self, result):
        return [(signal["kind"], signal["key"]) for signal in result["signals"]]

    def test_signals_from_the_event_stream_and_the_stock(self):
        result = self.detector._detect(end=END)

        self.assertEqual(
            self.signals(result),
            [("zero_result_query", "teapot"), ("out_of_stock_demand", str(self.sold_out.id))],
        )
        out_of_stock = result["signals"][1]
        self.assertEqual((out_of_stock["value"], out_of_stock["details"]["free_qty"]), (15, 0.0))
        self.assertEqual(set(self.client.indices), {"shop-events"})
        self.assertEqual(result["window"]["end"], END)
        self.assertEqual(result["settings"]["window_days"], 7)

    def test_the_thresholds_come_from_the_settings(self):
        settings = self.env["res.config.settings"].create(
            {"lost_demand_detect_zero_result_min_searches": 4, "lost_demand_detect_window_days": 3}
        )
        settings.set_values()
        parameter = self.env["ir.config_parameter"].sudo().get_param
        self.assertEqual(parameter("website_sale_lost_demand.detect_zero_result_min_searches"), "4")

        result = self.detector._detect(end=END)

        self.assertEqual(self.signals(result), [("out_of_stock_demand", str(self.sold_out.id))])
        self.assertEqual(result["settings"]["window_days"], 3)

    def test_the_settings_page_shows_the_defaults(self):
        settings = self.env["res.config.settings"].create({})
        self.assertEqual(
            (
                settings.lost_demand_detect_window_days,
                settings.lost_demand_detect_zero_result_min_searches,
                settings.lost_demand_detect_unsatisfied_min_searches,
                settings.lost_demand_detect_unsatisfied_min_rate,
                settings.lost_demand_detect_out_of_stock_min_score,
                settings.lost_demand_detect_min_sessions,
                settings.lost_demand_detect_answer_seconds,
                settings.lost_demand_detect_trend_band,
            ),
            (7, 2, 3, 0.5, 15, 2, 120, 0.2),
        )

    def test_the_settings_page_refuses_an_unusable_threshold(self):
        for values, label in (
            (
                {"lost_demand_detect_window_days": 0},
                '"Window (days)" must be a whole number of at least 1, not 0',
            ),
            (
                {"lost_demand_detect_unsatisfied_min_rate": 1.5},
                '"Unsatisfied: share at least" must be above 0',
            ),
            ({"lost_demand_detect_min_sessions": -1}, '"Distinct shoppers at least" must be a whole number'),
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError) as caught:
                self.env["res.config.settings"].create(values)
            self.assertIn(label, str(caught.exception))
            self.assertNotIn("window_days", str(caught.exception))

    def test_every_wrong_threshold_is_named(self):
        with self.assertRaises(ValidationError) as caught:
            self.env["res.config.settings"].create(
                {"lost_demand_detect_window_days": 0, "lost_demand_detect_trend_band": -1.0}
            )
        self.assertIn('"Window (days)"', str(caught.exception))
        self.assertIn('"Trend band"', str(caught.exception))

    def test_every_threshold_field_matches_a_service_setting(self):
        fields = {
            name for name in self.env["res.config.settings"]._fields if name.startswith("lost_demand_detect_")
        }
        self.assertEqual(
            fields,
            {
                settings_module.DETECTION_FIELD_PREFIX + name
                for name in vars(settings_module.DETECTION_DEFAULTS)
            },
        )

    def test_an_unreadable_parameter_falls_back_to_its_default(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "website_sale_lost_demand.detect_zero_result_min_searches", "many"
        )
        with self.assertLogs("odoo.addons.website_sale_lost_demand.models.lost_demand_detector", "WARNING"):
            result = self.detector._detect(end=END)
        self.assertEqual(result["settings"]["zero_result_min_searches"], 2)

    def test_elasticsearch_down_is_a_clear_error_and_writes_nothing(self):
        self.client.down = True
        with self.assertRaises(DetectionUnavailable) as caught:
            self.detector._detect(end=END)
        self.assertIn("connection refused", str(caught.exception))
