"""Shop search through Elasticsearch, with Odoo's own search as the fallback (Task 3.3, FR1-FR3).

Odoo 19.0 source (`.odoo-src/odoo/addons`), read before overriding:

- website_sale/controllers/main.py, `WebsiteSale.shop()` (l.285): calls `_shop_lookup_products()` (l.370) for
  the products and their count, then `_get_shop_domain()` (l.375) for the price range (l.383), the category
  list (l.426) and the attribute filters (l.478); the pager slices the products in their order (l.467).
- `WebsiteSale._shop_lookup_products()` (l.239): `website._search_with_fuzzy("products_only", ...)`
  (website/models/website.py l.2052) = `product.template._search_get_detail()` (website_sale/models/
  product_template.py l.873: published, website, company, category, tags, price, attributes) AND every
  word `ilike` the name, reference or descriptions, in the shop's sort order, plus a similar-word retry.
- `WebsiteSale._get_shop_domain()` (l.158): the same filters without tags and price, with the words.

What we change, only when there is a search text and the engine is an Elasticsearch one:

1. Elasticsearch ranks the products (services/shop_search.py, at most `search_max_hits`).
2. Odoo keeps only the ranked products that its own base domain of `_search_get_detail()` allows, as the
   shopper (same access rules as the native search), and keeps Elasticsearch's order — or sorts them with the
   shop's order when the shopper picked one in the sort menu.
3. `_get_shop_domain()` matches "the products Elasticsearch found" instead of the words, so categories,
   attributes and the price range describe the products shown.

On any Elasticsearch problem (error, timeout, open circuit, missing settings, odd answer) `super()` runs:
the shopper gets Odoo's native results and never an error page. `EsClient.guarded()` logs a warning once
per breaker opening; single fallbacks are logged at debug level, without the query text.

Events (Task 4.3, docs/ai/01_ARCHITECTURE.md §9), after Odoo built the page (its response is lazy: the
template is rendered after the controller returns, so the values can still be changed):

- `WebsiteSale.shop()` (l.285) with a search text and the products page rendered: one `search` event (the
  search as typed, the count and page shown, category and price filters, the engine and `took_ms` of this
  request's SearchOutcome), and `lost_demand_link_params` in the page values, which adds `sid` and `pos` to
  each result link (views/website_templates.xml). A redirect or an error page logs nothing.
- `WebsiteSale.product()` (l.559) with the product page rendered: `click` when `sid` is a UUID and `pos` an
  integer 1-10,000, else `product_view`. The 301 redirects of that method log nothing (the page they lead to
  does). A `click` also stores [template ID, search ID] in the shopper's Odoo session (`request.session`,
  odoo/http.py `Session`: JSON values, saved with the response when changed), so that adding this product to
  the cart can carry the search ID (controllers/cart.py, Task 6.1a). At most 20 pairs, one per product.

Any error while building an event is caught and counted (models/event_outbox.py `LOST`): the page is served.
"""

import logging
import os

# Not used here: loaded with the server, so that no shopper waits for it. services/es_client.py imports it at
# the first call, inside the 0.5 s search limit; that import takes 0.2-0.7 s, so the first searches of every
# Odoo process were answered by Odoo's own search (Task 8.0e). A declared dependency of the manifest.
import elasticsearch  # noqa: F401
from odoo import http
from odoo.addons.website_sale.controllers.main import WebsiteSale
from odoo.fields import Domain
from odoo.http import STORED_SESSION_BYTES, request

from ..models.event_outbox import LOST
from ..services import events as shop_events
from ..services.config import ConfigError, load_test_key
from ..services.es_client import EsService, EsUnavailable, shared_service
from ..services.facets import Selection
from ..services.product_index import PRODUCTS
from ..services.query_builder import ODOO, MalformedResponse, SearchFilters, clean_query
from ..services.shop_search import (
    ENGINE_USED_HEADER,
    ODOO_FALLBACK,
    SearchOutcome,
    choose_engine,
    search_template_ids,
)

_logger = logging.getLogger(__name__)
# Attribute of the current `odoo.http.request` holding this request's SearchOutcome (one request, one search).
OUTCOME_ATTRIBUTE = "lost_demand_search"
# Value of the products page: (product, query parameters) -> the parameters of that product's link.
LINK_PARAMS = "lost_demand_link_params"
PRODUCTS_TEMPLATE = "website_sale.products"
PRODUCT_TEMPLATE = "website_sale.product"
_no_secret_logged = False


def es_service() -> EsService:
    """The process-wide Elasticsearch service; tests patch this function."""
    return shared_service()


def search_alias() -> str:
    """The product alias shop searches read; tests patch it to use their own index."""
    return PRODUCTS.alias


def event_secret() -> str:
    """The session hashing secret ("" = no events); tests patch this function."""
    return shop_events.hash_secret(os.environ)


def event_origin() -> shop_events.Origin | None:
    """Who sent this request, for its events; None when events are off (logged once per process)."""
    global _no_secret_logged
    secret = event_secret()
    if not secret:
        if not _no_secret_logged:
            _no_secret_logged = True
            _logger.warning(
                "Shop events are off: %s is not set (run `uv run shop env init`, then "
                "`docker compose up -d odoo`)",
                shop_events.HASH_SECRET,
            )
        return None
    # The first 42 characters identify the session and survive Odoo's periodic soft rotation
    # (odoo/http.py, `SessionStore.rotate`); a login or logout changes them (accepted, Task 4.3).
    session_key = (getattr(request.session, "sid", "") or "")[:STORED_SESSION_BYTES]
    return shop_events.request_origin(
        request.httprequest.headers, load_test_key(os.environ), secret, session_key
    )


def _rendered(response, template: str) -> bool:
    return bool(getattr(response, "is_qweb", False)) and response.template == template


def _positive_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def search_outcome() -> SearchOutcome | None:
    """This request's search outcome, if the shop lookup ran."""
    return getattr(request, OUTCOME_ATTRIBUTE, None)


class WebsiteSaleLostDemand(WebsiteSale):
    @http.route()
    def shop(self, page=0, category=None, search="", min_price=0.0, max_price=0.0, tags="", **post):
        response = super().shop(
            page=page,
            category=category,
            search=search,
            min_price=min_price,
            max_price=max_price,
            tags=tags,
            **post,
        )
        if search and _rendered(response, PRODUCTS_TEMPLATE):
            self._lost_demand_search_event(response.qcontext, search, min_price, max_price)
        return response

    @http.route()
    def product(self, product, category=None, pricelist=None, **kwargs):
        response = super().product(product, category=category, pricelist=pricelist, **kwargs)
        if _rendered(response, PRODUCT_TEMPLATE):
            self._lost_demand_product_event(response.qcontext, kwargs.get("sid"), kwargs.get("pos"))
        return response

    def _shop_lookup_products(self, options, post, search, website):
        selection = self._lost_demand_selection(options, post)
        choice = choose_engine(request.httprequest.headers, load_test_key(os.environ))
        text = clean_query(search)
        if not text or choice.engine == ODOO:
            # No search text (category browsing) or the evaluation asked for Odoo: the native lookup.
            return self._lost_demand_native(choice, search, ODOO, "", options, post, website, selection)
        try:
            service = es_service()
            filters = SearchFilters(website_id=website.id, category_ids=self._lost_demand_categories(options))
            hits = search_template_ids(
                service,
                search_alias(),
                choice.engine,
                text,
                filters,
                service.config.search_max_hits,
                request.env["lost_demand.synonym"]._active_rules(),
                selection,
            )
        except (EsUnavailable, ConfigError, MalformedResponse) as error:
            _logger.debug("shop search answered by Odoo: %s", error)
            return self._lost_demand_native(
                choice, search, ODOO_FALLBACK, type(error).__name__, options, post, website, selection
            )
        products = self._lost_demand_products(hits.ids, options, post, website)
        self._lost_demand_record(
            choice,
            SearchOutcome(search, choice.engine, hits.ids, hits.took_ms, hits.facets, selection),
        )
        _logger.debug(
            "shop search: engine %s, %d hits, %d shown, took %s ms",
            choice.engine,
            len(hits.ids),
            len(products),
            hits.took_ms,
        )
        # No similar-word term: Elasticsearch's answer is final, typo tolerance is part of the query.
        return False, len(products), products

    def _get_shop_domain(self, search, category, attribute_value_dict, search_in_description=True):
        outcome = search_outcome()
        if outcome is None or not outcome.served_by_elasticsearch or search != outcome.search:
            return super()._get_shop_domain(search, category, attribute_value_dict, search_in_description)
        # Odoo's domain without the words (sale_product_domain, category, attributes), limited to the
        # products Elasticsearch found: what `shop()` derives from it then describes the products shown.
        without_words = super()._get_shop_domain("", category, attribute_value_dict, search_in_description)
        return without_words & Domain("id", "in", list(outcome.hit_ids))

    # --- filters with counts (Task 9.2) ---

    def _shop_get_query_url_kwargs(self, search, min_price, max_price, order=None, tags=None, **kwargs):
        """Every link of the page (pager, sort, categories) keeps the brand and the stock filter."""
        values = super()._shop_get_query_url_kwargs(
            search, min_price, max_price, order=order, tags=tags, **kwargs
        )
        return {
            **values,
            "brand": clean_query(kwargs.get("brand")),
            "in_stock": "1" if kwargs.get("in_stock") == "1" else None,
        }

    def _get_search_options(self, **kwargs):
        return {
            **super()._get_search_options(**kwargs),
            "lost_demand_brand": clean_query(kwargs.get("brand")),
        }

    def _get_additional_shop_values(self, values, **kwargs):
        result = super()._get_additional_shop_values(values, **kwargs)
        outcome = search_outcome()
        if outcome is not None and outcome.facets is not None:
            facets = outcome.facets
            ids = [int(value.key) for value in facets.categories]
            names = {
                category.id: category
                for category in request.env["product.public.category"].search([("id", "in", ids)])
            }
            result["lost_demand_facets"] = facets
            result["lost_demand_facet_categories"] = [
                (names[int(value.key)], value.count) for value in facets.categories if int(value.key) in names
            ]
            result["lost_demand_selection"] = outcome.selection
        return result

    def _lost_demand_selection(self, options, post):
        return Selection(
            brand=clean_query(post.get("brand")).lower(),
            price_min=_positive_float(options.get("min_price")) or 0.0,
            price_max=_positive_float(options.get("max_price")) or 0.0,
            in_stock_only=post.get("in_stock") == "1",
        )

    # --- helpers (prefixed: never collide with an Odoo method) ---

    def _lost_demand_search_event(self, values, search, min_price, max_price):
        """One `search` event for the page shown, and the click parameters of its links. Never raises."""
        try:
            origin = event_origin()
            if origin is None:
                return
            outcome = search_outcome()
            pager = values.get("pager") or {}
            category = values.get("category")
            search_id = shop_events.new_id()
            event = shop_events.search_event(
                origin,
                search_id=search_id,
                query=search,
                result_count=int(values.get("search_count") or 0),
                page=int((pager.get("page") or {}).get("num") or 1),
                engine=outcome.engine if outcome else ODOO,
                took_ms=outcome.took_ms if outcome else None,
                filters=shop_events.SearchFilters(
                    category_id=category.id if category else None,
                    price_min=_positive_float(min_price),
                    price_max=_positive_float(max_price),
                    brand=(outcome.selection.brand or None) if outcome else None,
                    in_stock_only=(outcome.selection.in_stock_only or None) if outcome else None,
                ),
            )
            if event is None:
                return
            request.env["lost_demand.event.outbox"]._log_event(event)
            offset = int(pager.get("offset") or 0)
            positions = {
                product.id: offset + index
                for index, product in enumerate(values.get("products") or (), start=1)
            }

            def link_params(product, params):
                position = positions.get(product.id)
                if position is None:
                    return params
                return {**(params or {}), "sid": search_id, "pos": position}

            values[LINK_PARAMS] = link_params
        except Exception as error:  # an event never breaks the shop page
            LOST.record("search", error)

    def _lost_demand_product_event(self, values, sid, pos):
        """`click` (valid `sid` and `pos`) or `product_view` for the product page shown. Never raises."""
        try:
            origin = event_origin()
            product = values.get("product")
            if origin is None or not product:
                return
            facts = self._lost_demand_product_facts(product, values.get("category"))
            click = shop_events.parse_click(sid, pos)
            if click:
                event = shop_events.click_event(origin, search_id=click[0], position=click[1], product=facts)
            else:
                event = shop_events.product_view_event(origin, product=facts)
            request.env["lost_demand.event.outbox"]._log_event(event)
        except Exception as error:  # an event never breaks the product page
            LOST.record("product", error)
            return
        if click:
            self._lost_demand_remember_search(product, click[0])

    def _lost_demand_remember_search(self, product, search_id):
        """Remember in the session that `product` was reached from search `search_id`, for the cart's
        `add_to_cart` event (Task 6.1a). Never raises: a failure only costs a later add its search ID."""
        try:
            key = shop_events.CLICKED_SEARCHES_KEY
            request.session[key] = shop_events.remember_clicked_search(
                request.session.get(key), product.id, search_id
            )
        except Exception as error:  # the click event is already logged: nothing lost, the page is served
            _logger.warning("Search ID not remembered for the cart: %s", type(error).__name__)

    def _lost_demand_product_facts(self, product, category):
        """sudo: the event describes the product as the shop knows it (stock, brand), not what the visitor may
        read; the visitor has already been allowed to see this product page."""
        template = product.sudo()
        facts = request.env["lost_demand.product.index"].sudo()._event_product_facts(template)[template.id]
        # The category of the page's URL, else the product's first public category.
        return shop_events.with_category(facts, category.name if category else None)

    def _lost_demand_native(self, choice, search, engine, reason, options, post, website, selection):
        self._lost_demand_record(choice, SearchOutcome(search, engine, reason=reason, selection=selection))
        # Odoo answers: it applies the stock filter itself (models/product_template.py); the brand always.
        options["lost_demand_in_stock"] = selection.in_stock_only
        return super()._shop_lookup_products(options, post, search, website)

    def _lost_demand_record(self, choice, outcome):
        setattr(request, OUTCOME_ATTRIBUTE, outcome)
        if choice.trusted:
            request.future_response.headers[ENGINE_USED_HEADER] = outcome.engine

    def _lost_demand_categories(self, options):
        """The selected category and its subcategories, for Elasticsearch's filter.

        sudo: only narrows Elasticsearch's candidates the way Odoo's `child_of` filter will (a superset at
        worst); Odoo's own domain decides what the shopper may see.
        """
        try:
            category_id = int(options.get("category") or 0)
        except (TypeError, ValueError):
            return ()
        if not category_id:
            return ()
        categories = request.env["product.public.category"].sudo().search([("id", "child_of", category_id)])
        return tuple(categories.ids)

    def _lost_demand_products(self, ranked_ids, options, post, website):
        """The ranked products Odoo's shop filters allow, in Elasticsearch's order (or the chosen sort)."""
        Product = request.env["product.template"].with_context(bin_size=True)
        if not ranked_ids:
            return Product
        order = self._get_search_order(post)
        detail = Product._search_get_detail(website, order, options)
        domain = Domain.AND(detail["base_domain"]) & Domain("id", "in", list(ranked_ids))
        if post.get("order"):
            # The shopper picked a sort (price, name, newest...): Odoo's order over Elasticsearch's hits.
            return Product.search(domain, order=order)
        allowed = Product.search(domain)
        rank = {template_id: position for position, template_id in enumerate(ranked_ids)}
        return allowed.sorted(key=lambda product: rank[product.id])
