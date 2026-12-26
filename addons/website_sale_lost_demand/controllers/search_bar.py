"""Search-bar suggestions through Elasticsearch, with fallback to Odoo's (Task 9.1, FR4).

Overridden in Odoo 19.0: website/controllers/main.py `Website.autocomplete()` (route
/website/snippet/autocomplete), itself extended by website_sale/controllers/website.py (display currency).
For the shop's search bar (`search_type` "products"), popular searches and product names come from
Elasticsearch in one request of at most 100 ms; `super()` still renders the products (price, image, category
links). Popular searches are added first as ordinary rows of the answer, so Odoo's search-bar code and
template are unchanged. Any failure: Odoo's own suggestions, as before.
"""

import logging
from urllib.parse import quote_plus

from markupsafe import escape
from odoo import http
from odoo.addons.website_sale.controllers.website import Website
from odoo.http import request

from ..models.website import SUGGESTIONS_ATTRIBUTE
from ..services.config import ConfigError
from ..services.es_client import EsUnavailable
from ..services.product_index import PRODUCTS
from ..services.query_builder import MalformedResponse, SearchFilters, clean_query
from ..services.suggestions import MIN_LETTERS, suggest
from . import main

_logger = logging.getLogger(__name__)
SEARCH_TYPES = ("products", "products_only")
MAX_POPULAR = 2  # of the five rows of the search bar


class WebsiteLostDemand(Website):
    @http.route()
    def autocomplete(self, search_type=None, term=None, order=None, limit=5, max_nb_chars=999, options=None):
        def native():
            return super(WebsiteLostDemand, self).autocomplete(
                search_type, term, order, limit, max_nb_chars, options
            )

        text = clean_query(term)
        if (
            search_type not in SEARCH_TYPES
            or len(text) < MIN_LETTERS
            or (options or {}).get("category")  # inside a category: Odoo's own, it knows the category
            or not request.website.has_ecommerce_access()
        ):
            return native()
        try:
            found = suggest(
                main.es_service(),
                PRODUCTS.alias,
                text,
                SearchFilters(website_id=request.website.id),
                MAX_POPULAR,
            )
        except (EsUnavailable, ConfigError, MalformedResponse) as error:
            _logger.debug("search bar answered by Odoo: %s", error)
            return native()

        popular = [
            {
                "_fa": "fa-search",
                "name": escape(query),
                "website_url": f"/shop?search={quote_plus(query)}",
            }
            for query in found.queries[:MAX_POPULAR]
        ]
        setattr(request, SUGGESTIONS_ATTRIBUTE, found)
        # No similar-word search by Odoo after an empty answer: Elasticsearch already allowed for typos.
        options = {**(options or {}), "allowFuzzy": False}
        answer = native()
        if popular:
            rows = [*popular, *answer["results"]][: max(int(limit), 1)]
            answer = {
                **answer,
                "results": rows,
                "results_count": answer["results_count"] + len(popular),
                "parts": {**answer["parts"], "name": True, "website_url": True},
            }
        return answer
