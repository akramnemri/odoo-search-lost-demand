"""Lost-demand detection from Odoo (Task 6.1b, FR8): the service of services/lost_demand.py, wired to the
module's Elasticsearch client, its settings and Odoo's stock.

No table: `lost_demand.detector` only computes. Task 6.2 stores the signals (`lost_demand.signal`) and the
run (`lost_demand.run`) and calls it from a scheduled action. Until then, from `odoo shell`:

    env["lost_demand.detector"]._detect()            # window of the settings, ending now
    env["lost_demand.detector"]._detect(end=datetime(2026, 12, 16, 12, 0, tzinfo=UTC))

The method is private, so it cannot be called over JSON-2. Odoo 19.0 source read (.odoo-src/odoo/addons):
- base/models/ir_config_parameter.py, `IrConfigParameter.get_param` (string or False): the thresholds,
  written by the settings page (models/res_config_settings.py, `config_parameter=`);
- the stock of a product is the one the product index uses (models/product_index.py `_free_quantities`:
  `ProductProduct.free_qty` in the website's warehouse, summed over the variants); only storable templates
  (`ProductTemplate.is_storable`) can be out of stock: a service or consumable is always sellable.

Elasticsearch: each request goes through `EsService.admin_call` (hard deadline, outside the shoppers'
circuit breaker), as a background job; read only, on the `shop-events` data stream (`odoo_app` may read it).
"""

import logging
from dataclasses import asdict

from odoo import api, models

from ..services import lost_demand
from ..services.es_client import DeadlineExceeded, describe_error
from ..services.event_sender import STREAM
from . import res_config_settings

_logger = logging.getLogger(__name__)
REQUEST_TIMEOUT_SECONDS = (
    30.0  # one aggregation page; a 7-day window of shop events answers in well under that
)


class DetectionUnavailable(Exception):
    """Elasticsearch could not answer the detection (down, slow, refused, or an unreadable answer)."""


class LostDemandDetector(models.AbstractModel):
    _name = "lost_demand.detector"
    _description = "Lost-demand detection (computes signals, stores nothing)"

    @api.model
    def _detection_settings(self):
        # sudo: system parameters are technical; any user who may start the job reads the same thresholds.
        settings, rejected = lost_demand.settings_from(self.env["ir.config_parameter"].sudo().get_param)
        if rejected:
            _logger.warning("Lost-demand settings unreadable, defaults used for: %s", ", ".join(rejected))
        return settings

    @api.model
    def _stock_of(self, template_ids):
        """{template ID: free quantity} for the storable, existing templates among `template_ids`."""
        # sudo: detection describes the shop's stock, not what the user who starts it may read.
        templates = self.env["product.template"].sudo().browse(template_ids).exists().filtered("is_storable")
        free = self.env["lost_demand.product.index"].sudo()._free_quantities(templates)
        return {template.id: free.get(template.id, 0.0) for template in templates}

    @api.model
    def _detect(self, end=None):
        """The signals of the window ending at `end` (an aware datetime; default now), as plain values:
        {"window": {...}, "settings": {...}, "scanned": {...}, "signals": [{...}, ...]}.
        Raises DetectionUnavailable when Elasticsearch cannot answer; nothing is written."""
        service = res_config_settings.get_es_service()  # module attribute: tests patch it
        errors = (*service.client_errors(), DeadlineExceeded, lost_demand.DetectionError)

        def search(body):
            # Runs in the client's worker thread: uses only the client it receives (es_client.py).
            response = service.admin_call(
                lambda client: client.search(index=STREAM, body=body), timeout=REQUEST_TIMEOUT_SECONDS
            )
            return getattr(response, "body", response)

        try:
            detection = lost_demand.detect(search, self._stock_of, self._detection_settings(), end=end)
        except errors as error:
            _logger.warning("Lost-demand detection failed: %s", type(error).__name__)
            raise DetectionUnavailable(
                f"Elasticsearch could not answer the detection: {describe_error(error)}"
            ) from error
        _logger.info(
            "Lost-demand detection %s -> %s: %s signals (%s)",
            detection.window.start.isoformat(),
            detection.window.end.isoformat(),
            len(detection.signals),
            ", ".join(f"{name} {count}" for name, count in detection.scanned.items()),
        )
        return {
            "window": asdict(detection.window),
            "settings": asdict(detection.settings),
            "scanned": dict(detection.scanned),
            "signals": [asdict(signal) for signal in detection.signals],
        }
