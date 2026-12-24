"""The search bar's products come from Elasticsearch (Task 9.1).

website/models/website.py `_search_exact(search_details, search, limit, order)` runs one lookup per model
(categories, products) and returns the total and the details, which `_search_render_results` then renders
(price, image, link). For the request of the search bar only (controllers/search_bar.py), the product lookup
is replaced by the ranked products of Elasticsearch, still limited by Odoo's own `base_domain`.
"""

from odoo import models
from odoo.fields import Domain
from odoo.http import request

# Attribute of the current request: services.suggestions.Suggestions.
SUGGESTIONS_ATTRIBUTE = "lost_demand_suggestions"


class Website(models.Model):
    _inherit = "website"

    def _search_exact(self, search_details, search, limit, order):
        found = getattr(request, SUGGESTIONS_ATTRIBUTE, None) if request else None
        if found is None:
            return super()._search_exact(search_details, search, limit, order)
        total, results = 0, []
        for detail in search_details:
            if detail["model"] != "product.template":
                count, rendered = super()._search_exact([detail], search, limit, order)
                total += count
                results += rendered
                continue
            Product = self.env["product.template"]
            allowed = Product.search(
                Domain.AND(detail["base_domain"]) & Domain("id", "in", list(found.product_ids))
            )
            rank = {template_id: position for position, template_id in enumerate(found.product_ids)}
            detail["results"] = allowed.sorted(key=lambda product: rank[product.id])[:limit]
            # Fewer than asked for: Odoo's rules removed some, so what is left is all there is.
            detail["count"] = max(len(allowed), found.product_count if len(allowed) >= limit else 0)
            total += detail["count"]
            results.append(detail)
        return total, results
