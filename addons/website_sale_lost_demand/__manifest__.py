{
    "name": "Lost-Demand Search",
    "summary": "Elasticsearch shop search with fallback, and restocking from lost demand",
    "description": """
School project (ERP + Big Data). Shop search runs on Elasticsearch (free Basic license) with a
fallback to Odoo's own search; searches, clicks, carts and purchases become restocking decisions.

Task 1.3 (skeleton): Elasticsearch connection settings from the environment, read-only cluster status in
Website settings, circuit breaker, security group.
Task 2.4a: product brand (filled by the catalog importer).
Task 3.1: product index in Elasticsearch (definition in elastic/products/), full rebuild with an alias swap,
index status and rebuild button in Website settings.
Task 3.2: incremental sync within 60 s: product, variant, category and stock changes go to an outbox in
the same transaction; a cron job (triggered at once) sends them in bulk, with retries; backlog in settings.
Task 3.3: shop search through Elasticsearch (engines es_plain, es_tuned, es_tuned_stock): Elasticsearch ranks,
Odoo filters with its own rules and keeps the order; any Elasticsearch problem falls back to Odoo's search.
Task 3.6: search synonyms managed in Odoo (Website > Configuration > Search synonyms), sent to
Elasticsearch's synonyms set by the sync job; typed words rank before synonym-only matches.
Task 4.3: search, click and product_view events (anonymous session hash, masked queries) written to an
outbox in the request's transaction and sent in bulk to the shop-events data stream by a job woken after
the commit (ADR-008).
Task 4.4: add_to_cart and remove_from_cart events from the cart routes (quantities before and after Odoo's
change), the session stored on the order, and one purchase event per product line when a shop order is
confirmed (same transaction as the confirmation).
Task 6.1b: lost-demand detection service (zero-result, unsatisfied and out-of-stock signals; thresholds in
Website settings).
Task 6.2: lost-demand runs and signals stored in Odoo by an hourly job (and "Run now"), one run at a time;
Purchase > Lost demand for buyers and shop managers.
Task 6.3: restock proposals for out-of-stock demand; the buyer approves (draft RFQ per vendor, never
confirmed automatically) or dismisses with a reason.
Task 6.3b: basic "customers asked for" entries (queries that found nothing useful, out-of-stock products
without a vendor); the buyer marks them handled or ignores them.
""",
    "version": "19.0.0.12.0",
    "category": "Website/Website",
    "author": "Lost Demand Project",
    "license": "LGPL-3",
    # Only what this version needs: website_sale_stock for stock quantities in the product index (Task 3.1);
    # purchase for the buyer group and the Purchase menu of the lost-demand signals (Task 6.2); purchase_stock
    # for the restock proposals (Task 6.3): a confirmed RFQ makes the receipt that brings the stock back.
    "depends": ["website_sale", "website_sale_stock", "purchase_stock"],
    "external_dependencies": {"python": ["elasticsearch"]},
    "data": [
        "security/website_sale_lost_demand_groups.xml",
        "security/ir.model.access.csv",
        "data/ir_cron_data.xml",
        "views/synonym_views.xml",
        "views/lost_demand_views.xml",
        "views/lost_demand_proposal_views.xml",
        "views/lost_demand_asked_for_views.xml",
        "views/res_config_settings_views.xml",
        "views/product_template_views.xml",
        "views/website_templates.xml",
        "data/lost_demand_synonym_data.xml",
    ],
    "installable": True,
    "application": False,
}
