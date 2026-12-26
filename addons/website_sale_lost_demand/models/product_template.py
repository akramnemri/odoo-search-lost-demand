"""Product brand (Task 2.4a) and the product changes that reach the index (Task 3.2).

Brand: Odoo 19.0 Community has no brand field on products (checked in .odoo-src/odoo/addons/product and
website_sale). The ESCI catalog has one, and the product index searches and boosts it, so the module adds
a plain text field. The catalog importer (`uv run shop import catalog`) fills it; shop managers can edit it on
the product form.

Index hooks (Task 3.2): every override calls `super()` first and then only adds template IDs to the outbox
(`lost_demand.index.queue._enqueue`); nothing here talks to Elasticsearch or can fail a save.
- product.template `create`, `write` (odoo/addons/product/models/product_template.py; publishing is a
  `write` of `is_published`, odoo/addons/website/models/mixins.py), `unlink` (also reached when the last
  variant is deleted, product/models/product_product.py `unlink`);
- product.product `create`, `write`, `unlink`: variant changes the template does not see;
- product.public.category `write` (name) and `unlink`: the index stores category names and IDs.
"""

from odoo import api, fields, models
from odoo.tools.sql import escape_psql

# Template fields that change a document (services/product_index.py, build_document) or whether the product
# is indexed at all (`lost_demand.product.index._indexable_domain`, plus `active`).
INDEXED_TEMPLATE_FIELDS = frozenset(
    {
        "name",
        "default_code",
        "description_sale",
        "brand",
        "public_categ_ids",
        "list_price",
        "is_published",
        "website_published",
        "website_id",
        "active",
        "sale_ok",
        "type",
        "is_storable",
    }
)
INDEXED_VARIANT_FIELDS = frozenset({"active", "default_code", "product_tmpl_id"})


def _queue(env):
    return env["lost_demand.index.queue"]


class ProductTemplate(models.Model):
    _inherit = "product.template"

    brand = fields.Char(
        string="Brand", help="Brand of the product, as in the source catalog (ESCI for the demo shop)."
    )

    @api.model
    def _search_get_detail(self, website, order, options):
        """The shop's own filters plus the brand (every search) and the stock (when Odoo answers): Task 9.2.
        Odoo 19.0: website_sale/models/product_template.py builds `base_domain`, applied to every search."""
        detail = super()._search_get_detail(website, order, options)
        if options.get("lost_demand_brand"):
            detail["base_domain"].append([("brand", "=ilike", escape_psql(options["lost_demand_brand"]))])
        if options.get("lost_demand_in_stock"):
            # sudo: a visitor may not read stock quantities; only which products have some leaves the subquery.
            in_stock = self.sudo()._search(["|", ("is_storable", "=", False), ("qty_available", ">", 0)])
            detail["base_domain"].append([("id", "in", in_stock)])
        return detail

    @api.model_create_multi
    def create(self, vals_list):
        templates = super().create(vals_list)
        _queue(self.env)._enqueue(templates.ids)
        if len(templates) == 1:  # from "Create product" on a customers-asked-for entry (Task 9.3)
            self.env["lost_demand.asked_for"]._answered_by("created", templates)
        return templates

    def action_lost_demand_publish(self):
        """ "Publish" on a candidate of a customers-asked-for entry: Odoo's own rights on products apply."""
        self.ensure_one()
        self.is_published = True
        self.env["lost_demand.asked_for"]._answered_by("published", self)

    def write(self, vals):
        result = super().write(vals)
        if INDEXED_TEMPLATE_FIELDS.intersection(vals):
            _queue(self.env)._enqueue(self.ids)
        return result

    def unlink(self):
        template_ids = self.ids
        result = super().unlink()
        _queue(self.env)._enqueue(template_ids)  # the flush deletes their documents
        return result


class ProductProduct(models.Model):
    _inherit = "product.product"

    @api.model_create_multi
    def create(self, vals_list):
        variants = super().create(vals_list)
        _queue(self.env)._enqueue(variants.product_tmpl_id.ids)
        return variants

    def write(self, vals):
        before = self.product_tmpl_id.ids if "product_tmpl_id" in vals else []
        result = super().write(vals)
        if INDEXED_VARIANT_FIELDS.intersection(vals):
            _queue(self.env)._enqueue(before + self.product_tmpl_id.ids)
        return result

    def unlink(self):
        template_ids = self.with_context(active_test=False).product_tmpl_id.ids
        result = super().unlink()
        _queue(self.env)._enqueue(template_ids)
        return result


class ProductPublicCategory(models.Model):
    _inherit = "product.public.category"

    def _indexed_template_ids(self):
        templates = self.env["product.template"].sudo().with_context(active_test=False)
        return templates.search([("public_categ_ids", "in", self.ids)]).ids

    def write(self, vals):
        result = super().write(vals)
        if "name" in vals:
            _queue(self.env)._enqueue(self._indexed_template_ids())
        return result

    def unlink(self):
        template_ids = self._indexed_template_ids()
        result = super().unlink()
        _queue(self.env)._enqueue(template_ids)
        return result
