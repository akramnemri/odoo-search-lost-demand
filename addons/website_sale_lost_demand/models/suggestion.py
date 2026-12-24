"""Popular searches of the search bar (Task 9.1, FR4): the hourly job that rebuilds `shop-suggestions`.

Nothing is stored in Odoo: the events are the source, the index is derived from them
(services/suggestions.py).
"""

import logging
from datetime import UTC, datetime

from odoo import api, models

from ..services.config import ConfigError
from ..services.es_client import DeadlineExceeded, describe_error
from ..services.query_builder import MalformedResponse
from ..services.suggestions import refresh
from . import res_config_settings
from .index_queue import serves_the_shop

_logger = logging.getLogger(__name__)
REFRESH_TIMEOUT_SECONDS = 60.0


class LostDemandSuggestion(models.AbstractModel):
    _name = "lost_demand.suggestion"
    _description = "Popular searches for the search bar"

    @api.model
    def _cron_refresh(self):
        """Never raises: an outage only leaves the suggestions of the last hour in place."""
        if not serves_the_shop(self.env.cr.dbname):
            return
        try:
            service = res_config_settings.get_es_service()
            now = datetime.now(UTC)
            kept = service.admin_call(lambda client: refresh(client, now), REFRESH_TIMEOUT_SECONDS)
        except (ConfigError, DeadlineExceeded, MalformedResponse) as error:
            _logger.warning("Suggestions not refreshed: %s", describe_error(error))
        except Exception as error:
            if not isinstance(error, service.client_errors()):
                raise
            _logger.warning("Suggestions not refreshed: %s", describe_error(error))
        else:
            _logger.info("Suggestions refreshed: %d popular searches", kept)
