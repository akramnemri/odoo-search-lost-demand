"""Configure a fresh shop database. Runs INSIDE the Odoo container, in `odoo shell` (Task 1.2a).

`uv run shop db create` sends this file on stdin, followed by a call `configure(env, {...})` whose settings
carry the secrets: they never appear on a command line, in the environment of a process or in a log.
The last stdout line is `SHOP_RESULT <json>`; it holds the integration user's API key, which the host tool
writes to `.env` and never prints.

Facts checked in the 19.0 source (.odoo-src/odoo):
- a new database has the login `admin` with the password `admin` (base/data/res_users_data.xml);
- the main company currency is USD (base/data/res_company_data.xml) and, with no country set, installing
  `account` loads the generic chart of accounts (account/models/ir_module.py::write);
- guest checkout is `account_on_checkout = 'optional'` (website_sale/models/website.py);
- the demo provider installs in test mode, published (payment_demo/data/payment_provider_data.xml);
- `res.users.apikeys._generate(scope, name, expiration_date)`: scope None = global key, required by JSON-2
  (base/models/ir_http.py::_auth_method_bearer); no expiry is allowed for a system/sudo environment;
- `odoo shell` rolls back at the end unless the script commits (cli/shell.py);
- `sale.async_emails` = True makes `sale.order._send_order_notification_mail` leave the order e-mails
  (and their PDF) to the `sale.send_pending_emails_cron` cron instead of the shopper's request
  (sale/models/sale_order.py); setting the parameter also activates that cron
  (sale/models/ir_config_parameter.py::_sale_sync_linked_crons).
"""

import json

RESULT_PREFIX = "SHOP_RESULT "

# Rights for the host tools (catalog import in Task 2.4: products, vendors, vendor prices, stock);
# deliberately no Administration/Settings group (supervisor decision, 2026-10-29).
# In 19.0 only "Products / Create" may create products, variants, categories and vendor prices
# (product/security/ir.model.access.csv); it is implied by Settings alone, so it is listed explicitly.
INTEGRATION_GROUPS = (
    "base.group_user",
    "sales_team.group_sale_manager",
    "stock.group_stock_manager",
    "purchase.group_purchase_manager",
    "product.group_product_manager",
)


# Rendering the order PDF inside the shopper's request deadlocks Odoo's prefork workers: wkhtmltopdf loads the
# report CSS from Odoo itself and no worker is free (engineering log, M5 stall, 2026-12-16; supervisor's
# decision the same day).
ASYNC_EMAILS_PARAM = "sale.async_emails"
ASYNC_EMAILS_CRON = "sale.send_pending_emails_cron"
# Odoo schedules the cron once a day (sale/data/ir_cron.xml) and runs it early only when an order queues an
# e-mail. A run that fails (the shopper's next page writes the same guest contact: serialization failure) is
# not retried early, so a lone order's e-mail could wait a day: every minute instead (supervisor, 2026-12-16).
ASYNC_EMAILS_EVERY_MINUTES = 1


def configure_order_emails(env):
    """Send order e-mails by cron, every minute. Idempotent; returns whether the cron is active."""
    env["ir.config_parameter"].sudo().set_param(ASYNC_EMAILS_PARAM, "True")
    cron = env.ref(ASYNC_EMAILS_CRON)
    if not cron.active:
        raise RuntimeError(f"{ASYNC_EMAILS_CRON} stayed inactive after setting {ASYNC_EMAILS_PARAM}")
    # `nextcall` too: a new interval does not move a planned call, and runs started by a trigger (success or
    # failure) leave a future `nextcall` as it is (base/models/ir_cron.py::_reschedule_later). Due now, the
    # cron then moves `nextcall` one interval ahead after each run.
    cron.write(
        {
            "interval_number": ASYNC_EMAILS_EVERY_MINUTES,
            "interval_type": "minutes",
            "nextcall": env.cr.now(),
        }
    )
    return cron.active


def configure_payment(env):
    """Publish the demo provider in test mode and create its accounting line now. Idempotent.

    Odoo creates that line the first time a payment needs it (account_payment/models/payment_provider.py::
    _compute_journal_id -> _ensure_payment_method_line: search, then create). On a fresh database two shoppers
    who pay at the same moment in two Odoo workers create two lines, and every later payment fails with
    "Expected singleton: account.payment.method.line" (Task 8.0e). Reading the journal creates the line once.
    """
    provider = env.ref("payment.payment_provider_demo")
    if provider.state != "test" or not provider.is_published:
        provider.write({"state": "test", "is_published": True})
    if not provider.journal_id:
        raise RuntimeError("the demo payment provider has no bank journal")
    lines = env["account.payment.method.line"].search_count(
        [("payment_provider_id", "=", provider.id), ("journal_id", "!=", False)]
    )
    if lines != 1:
        raise RuntimeError(f"the demo payment provider has {lines} payment method lines, expected 1")
    return provider


def configure(env, settings):
    from odoo import Command

    demo_modules = env["ir.module.module"].search([("state", "=", "installed"), ("demo", "=", True)])
    if demo_modules:
        raise RuntimeError(f"demo data is installed in: {', '.join(demo_modules.mapped('name'))}")

    company = env.ref("base.main_company")
    company.write({"name": settings["company_name"]})
    if company.currency_id != env.ref("base.USD"):
        raise RuntimeError(f"company currency is {company.currency_id.name}, expected USD")

    website = env.ref("website.default_website")
    website.write({"name": settings["website_name"], "account_on_checkout": "optional"})

    provider = configure_payment(env)
    configure_order_emails(env)

    env.ref("base.user_admin").write({"password": settings["admin_password"]})

    integration_user = (
        env["res.users"]
        .with_context(no_reset_password=True)
        .create(
            {
                "name": "Shop integration (synthetic)",
                "login": settings["integration_login"],
                "group_ids": [Command.set([env.ref(xml_id).id for xml_id in INTEGRATION_GROUPS])],
            }
        )
    )
    # sudo(): only a system environment may create a key without an expiration date.
    api_key = env["res.users.apikeys"].with_user(integration_user).sudo()._generate(None, "shop tools", None)

    env.cr.commit()
    result = {
        "api_key": api_key,
        "company": company.name,
        "currency": company.currency_id.name,
        "chart_template": company.chart_template,
        "website": website.name,
        "lang": env.ref("base.user_admin").lang,
        "payment_provider": f"{provider.name} ({provider.state})",
        "async_order_emails": env["ir.config_parameter"].sudo().get_param(ASYNC_EMAILS_PARAM),
        "modules": sorted(env["ir.module.module"].search([("state", "=", "installed")]).mapped("name")),
    }
    print(RESULT_PREFIX + json.dumps(result))
