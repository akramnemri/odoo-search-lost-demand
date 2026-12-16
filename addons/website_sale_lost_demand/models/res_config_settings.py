"""Elasticsearch status and the product index in Website settings (docs/ai/01_ARCHITECTURE.md §6.2).

Extends res.config.settings (odoo/addons/base/models/res_config.py, ResConfigSettings) with computed,
non-stored fields only: nothing is saved by `execute()`/`set_values()`, which are not overridden.
Task 3.1 adds the product index status (alias, documents vs. products) and the "Rebuild product index" button;
Task 3.2 the outbox backlog (changes waiting, products refused, oldest change) and the definition check.
Access stays the standard one of res.config.settings: Settings administrators (base.group_system) only.
Task 6.1b adds the only stored settings of the module: the lost-demand thresholds (04 §8.2), kept as system
parameters by Odoo itself (`config_parameter=`, base/models/res_config.py `get_values`/`set_values`).
"""

from datetime import UTC, datetime

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from ..services.config import ConfigError
from ..services.es_client import ClusterStatus, EsService, shared_service
from ..services.index_sync import FAILING_AFTER_ATTEMPTS
from ..services.lost_demand import PARAMETER_PREFIX, DetectionSettings
from ..services.product_index import PRODUCTS, IndexStatus, load_definition

SYNONYMS_STATE_PARAM = "website_sale_lost_demand.synonyms_state"  # written by lost_demand.synonym
DETECTION_DEFAULTS = DetectionSettings()


def get_es_service() -> EsService:
    """The process-wide service; tests patch this function with a fake (tests/fake_es.py)."""
    return shared_service()


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    lost_demand_es_reachable = fields.Boolean(
        string="Elasticsearch reachable", compute="_compute_lost_demand_es_status"
    )
    lost_demand_es_message = fields.Char(
        string="Elasticsearch status", compute="_compute_lost_demand_es_status"
    )
    lost_demand_es_version = fields.Char(
        string="Elasticsearch version", compute="_compute_lost_demand_es_status"
    )
    lost_demand_es_license = fields.Char(
        string="Elasticsearch license", compute="_compute_lost_demand_es_status"
    )
    lost_demand_es_health = fields.Char(string="Cluster health", compute="_compute_lost_demand_es_status")
    lost_demand_es_circuit = fields.Char(string="Search circuit", compute="_compute_lost_demand_es_status")
    lost_demand_es_checked_at = fields.Datetime(
        string="Status checked at", compute="_compute_lost_demand_es_status"
    )

    lost_demand_index_message = fields.Char(
        string="Product index status", compute="_compute_lost_demand_index_status"
    )
    lost_demand_index_name = fields.Char(string="Index", compute="_compute_lost_demand_index_status")
    lost_demand_index_documents = fields.Integer(
        string="Documents", compute="_compute_lost_demand_index_status"
    )
    lost_demand_index_products = fields.Integer(
        string="Products to index", compute="_compute_lost_demand_index_status"
    )
    lost_demand_index_in_sync = fields.Boolean(string="In sync", compute="_compute_lost_demand_index_status")

    # Task 3.2: the outbox of product changes waiting to be sent (lost_demand.index.queue).
    lost_demand_queue_message = fields.Char(
        string="Product changes", compute="_compute_lost_demand_queue_status"
    )
    lost_demand_queue_waiting = fields.Integer(
        string="Changes waiting", compute="_compute_lost_demand_queue_status"
    )
    lost_demand_queue_failing = fields.Integer(
        string="Products refused", compute="_compute_lost_demand_queue_status"
    )
    lost_demand_queue_oldest = fields.Datetime(
        string="Oldest change", compute="_compute_lost_demand_queue_status"
    )

    # Task 3.6: search synonyms (lost_demand.synonym) and the last outcome of their sync to Elasticsearch.
    lost_demand_synonyms_count = fields.Integer(
        string="Synonym rules", compute="_compute_lost_demand_synonyms_status"
    )
    lost_demand_synonyms_message = fields.Char(
        string="Synonyms", compute="_compute_lost_demand_synonyms_status"
    )

    # Task 6.1b: lost-demand thresholds (04 §8.2), read by lost_demand.detector. Defaults from the service.
    lost_demand_detect_window_days = fields.Integer(
        string="Window (days)",
        config_parameter=PARAMETER_PREFIX + "window_days",
        default=DETECTION_DEFAULTS.window_days,
    )
    lost_demand_detect_zero_result_min_searches = fields.Integer(
        string="Zero-result: searches at least",
        config_parameter=PARAMETER_PREFIX + "zero_result_min_searches",
        default=DETECTION_DEFAULTS.zero_result_min_searches,
    )
    lost_demand_detect_unsatisfied_min_searches = fields.Integer(
        string="Unsatisfied: searches at least",
        config_parameter=PARAMETER_PREFIX + "unsatisfied_min_searches",
        default=DETECTION_DEFAULTS.unsatisfied_min_searches,
    )
    lost_demand_detect_unsatisfied_min_rate = fields.Float(
        string="Unsatisfied: share at least",
        config_parameter=PARAMETER_PREFIX + "unsatisfied_min_rate",
        default=DETECTION_DEFAULTS.unsatisfied_min_rate,
        digits=(3, 2),
    )
    lost_demand_detect_out_of_stock_min_score = fields.Integer(
        string="Out-of-stock: demand score at least",
        config_parameter=PARAMETER_PREFIX + "out_of_stock_min_score",
        default=DETECTION_DEFAULTS.out_of_stock_min_score,
    )
    lost_demand_detect_min_sessions = fields.Integer(
        string="Distinct shoppers at least",
        config_parameter=PARAMETER_PREFIX + "min_sessions",
        default=DETECTION_DEFAULTS.min_sessions,
    )
    lost_demand_detect_answer_seconds = fields.Integer(
        string="Answer time (seconds)",
        config_parameter=PARAMETER_PREFIX + "answer_seconds",
        default=DETECTION_DEFAULTS.answer_seconds,
    )
    lost_demand_detect_trend_band = fields.Float(
        string="Trend band",
        config_parameter=PARAMETER_PREFIX + "trend_band",
        default=DETECTION_DEFAULTS.trend_band,
        digits=(3, 2),
    )

    @api.constrains(
        "lost_demand_detect_window_days",
        "lost_demand_detect_zero_result_min_searches",
        "lost_demand_detect_unsatisfied_min_searches",
        "lost_demand_detect_unsatisfied_min_rate",
        "lost_demand_detect_out_of_stock_min_score",
        "lost_demand_detect_min_sessions",
        "lost_demand_detect_answer_seconds",
        "lost_demand_detect_trend_band",
    )
    def _check_lost_demand_detection(self):
        """Refuse a threshold the detection cannot use (the service checks the same rules)."""
        for settings in self:
            try:
                DetectionSettings(
                    window_days=settings.lost_demand_detect_window_days,
                    zero_result_min_searches=settings.lost_demand_detect_zero_result_min_searches,
                    unsatisfied_min_searches=settings.lost_demand_detect_unsatisfied_min_searches,
                    unsatisfied_min_rate=settings.lost_demand_detect_unsatisfied_min_rate,
                    out_of_stock_min_score=settings.lost_demand_detect_out_of_stock_min_score,
                    min_sessions=settings.lost_demand_detect_min_sessions,
                    answer_seconds=settings.lost_demand_detect_answer_seconds,
                    trend_band=settings.lost_demand_detect_trend_band,
                )
            except ValueError as error:
                raise ValidationError(
                    self.env._("Lost-demand detection: %(problem)s", problem=error)
                ) from error

    @api.model
    def _lost_demand_es_status(self) -> tuple[ClusterStatus, str]:
        """The cluster status and a one-line message for the administrator; never raises for an outage."""
        try:
            service = get_es_service()
        except ConfigError as error:
            status = ClusterStatus(reachable=False, error=str(error))
            return status, self.env._("Not configured: %(problem)s", problem=status.error)
        status = service.cluster_status()
        if status.reachable:
            return status, self.env._("Reachable")
        return status, self.env._(
            "Unreachable: %(error)s. The shop keeps working with Odoo's own search.", error=status.error
        )

    def _compute_lost_demand_es_status(self):
        # No @api.depends: the value comes from outside the database and is recomputed on every read
        # (EsClient caches it for a few seconds).
        status, message = self._lost_demand_es_status()
        checked_at = (
            datetime.fromtimestamp(status.checked_at, UTC).replace(tzinfo=None)
            if status.checked_at
            else False
        )
        license_text = f"{status.license_type} ({status.license_status})" if status.license_type else False
        for settings in self:
            settings.lost_demand_es_reachable = status.reachable
            settings.lost_demand_es_message = message
            settings.lost_demand_es_version = status.version or False
            settings.lost_demand_es_license = license_text
            settings.lost_demand_es_health = status.health or False
            settings.lost_demand_es_circuit = status.breaker or False
            settings.lost_demand_es_checked_at = checked_at

    def _compute_lost_demand_index_status(self):
        products = self.env["lost_demand.product.index"]._indexable_count()
        try:
            status = get_es_service().product_index_status()
        except ConfigError as error:
            status = IndexStatus(error=str(error))
        current = load_definition().version
        outdated = status.exists and status.definition_version != current
        in_sync = status.exists and not outdated and status.documents == products
        if status.error:
            message = self.env._("Unknown: %(error)s", error=status.error)
        elif not status.exists:
            message = self.env._("No product index yet: rebuild it.")
        elif outdated:
            message = self.env._(
                "Built from an older index definition (%(found)s, the module has %(current)s): rebuild the "
                "product index. Product changes wait until then.",
                found=status.definition_version or 1,
                current=current,
            )
        elif in_sync:
            message = self.env._("In sync: %(alias)s holds one document per product.", alias=PRODUCTS.alias)
        elif self.env["lost_demand.index.queue"].sudo().search_count([], limit=1):
            message = self.env._("Catching up: product changes are waiting to be sent (see below).")
        else:
            message = self.env._("Out of sync: rebuild the product index.")
        for settings in self:
            settings.lost_demand_index_message = message
            settings.lost_demand_index_name = ", ".join(status.indices) or False
            settings.lost_demand_index_documents = status.documents or 0
            settings.lost_demand_index_products = products
            settings.lost_demand_index_in_sync = in_sync

    def _compute_lost_demand_queue_status(self):
        waiting, failing, oldest = self.env["lost_demand.index.queue"]._backlog()
        if not waiting:
            message = self.env._("Up to date: no product change is waiting.")
        elif failing:
            message = self.env._(
                "%(failing)s products refused %(times)s times or more by Elasticsearch: see the server log. "
                "They are retried every hour.",
                failing=failing,
                times=FAILING_AFTER_ATTEMPTS,
            )
        else:
            message = self.env._("%(waiting)s product changes waiting to be sent.", waiting=waiting)
        for settings in self:
            settings.lost_demand_queue_message = message
            settings.lost_demand_queue_waiting = waiting
            settings.lost_demand_queue_failing = failing
            settings.lost_demand_queue_oldest = oldest or False

    @api.model
    def _compute_lost_demand_synonyms_status(self):
        count = self.env["lost_demand.synonym"].sudo().search_count([])
        state = self.env["ir.config_parameter"].sudo().get_param(SYNONYMS_STATE_PARAM) or ""
        if state.startswith("in sync"):
            message = self.env._("%(count)s active rules, sent to search.", count=count)
        elif state.startswith("error"):
            message = self.env._(
                "Not sent to search yet (%(error)s). The rules are kept in Odoo and sent when Elasticsearch "
                "answers, within a minute.",
                error=state.removeprefix("error: "),
            )
        else:
            message = self.env._(
                "%(count)s active rules; not sent yet (the sync job runs every minute).", count=count
            )
        for settings in self:
            settings.lost_demand_synonyms_count = count
            settings.lost_demand_synonyms_message = message

    def action_lost_demand_rebuild_index(self):
        """Settings button (administrators only): full rebuild, then a notification and a page reload."""
        result = self.env["lost_demand.product.index"]._rebuild()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": self.env._("Product index rebuilt"),
                "message": result.summary(),
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }
