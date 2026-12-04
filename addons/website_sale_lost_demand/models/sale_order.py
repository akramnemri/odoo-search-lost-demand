"""Purchase events (Task 4.4, FR6): one `purchase` event per product line of a confirmed shop order.

Odoo 19.0 source (`.odoo-src/odoo/addons`), read before overriding:

- sale/models/sale_order.py, `SaleOrder.action_confirm()` (l.1168): checks every order can be confirmed
  (raises `UserError` otherwise), writes `state = 'sale'`, runs `_action_confirm()`, may lock the orders and
  send the confirmation email. website_sale/models/sale_order.py `action_confirm()` (l.249) assigns the
  salesperson of website orders first, then calls it.
- Who calls it for a shop order: the payment flow, sale/models/payment_transaction.py
  `_check_amount_and_confirm_order()` (l.108), from `_post_process()` — in the shopper's request
  (`/payment/status/poll`) or in the payment post-processing cron, so outside any shop request.

What we add, after `super()` returned (the orders are confirmed): for each order with a `website_id`, one
event per line that sells a product — not a section or note line (`display_type`), not a delivery line
(`is_delivery`, delivery/models/sale_order_line.py), not a down payment. `order.id` = the order reference
(`name`), `order.line_amount` = the line total (`price_total`). The events go to the outbox of this
transaction (`_log_event`, pre-commit): a confirmation that fails or is rolled back logs nothing, an unpaid
or abandoned cart is never confirmed, and a back-office order (no `website_id`) is skipped.

The session hash, traffic and run ID of the events come from the order, where the cart routes stored them
(controllers/cart.py): the confirmation may run without a shopper's request. An order without a session
hash (a cart made before this version, or with events off) logs no purchase event.

Logging never raises into the confirmation: an error is caught and counted (event_outbox `LOST`).
"""

import logging

from odoo import fields, models

from ..services import events as shop_events
from .event_outbox import LOST

_logger = logging.getLogger(__name__)


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    def _lost_demand_sells_product(self):
        """True for a line that sells a product (what cart and purchase events count)."""
        self.ensure_one()
        return bool(
            self.product_id and not self.display_type and not self.is_delivery and not self.is_downpayment
        )


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # Filled by the cart routes (controllers/cart.py) for the purchase events. Administrators only: the hash
    # links an order to its session's events in Elasticsearch.
    lost_demand_session_id = fields.Char(
        string="Event session hash", copy=False, readonly=True, groups="base.group_system"
    )
    lost_demand_traffic = fields.Char(
        string="Event traffic", copy=False, readonly=True, groups="base.group_system"
    )
    lost_demand_run_id = fields.Char(
        string="Event run ID", copy=False, readonly=True, groups="base.group_system"
    )

    def action_confirm(self):
        result = super().action_confirm()
        self._lost_demand_purchase_events()
        return result

    def _lost_demand_origin_values(self, origin):
        """Store the origin of the cart's last change (sudo: the shopper cannot write these fields)."""
        values = {
            "lost_demand_session_id": origin.session_id,
            "lost_demand_traffic": origin.traffic,
            "lost_demand_run_id": origin.run_id or False,
        }
        for order in self.sudo():
            current = {
                "lost_demand_session_id": order.lost_demand_session_id,
                "lost_demand_traffic": order.lost_demand_traffic,
                "lost_demand_run_id": order.lost_demand_run_id,
            }
            if current != values:
                order.write(values)

    def _lost_demand_purchase_events(self):
        """One `purchase` event per product line of each confirmed shop order. Never raises."""
        try:
            orders = self.sudo().filtered("website_id")
            lines = orders.order_line.filtered(lambda line: line._lost_demand_sells_product())
            if not lines:
                return
            facts = (
                self.env["lost_demand.product.index"]
                .sudo()
                ._event_product_facts(lines.product_id.product_tmpl_id)
            )
            outbox = self.env["lost_demand.event.outbox"]
            for order in orders:
                origin = order._lost_demand_stored_origin()
                if origin is None:
                    _logger.info("No purchase events for order %s: no session hash on the order", order.id)
                    continue
                for line in lines.filtered(lambda line, order=order: line.order_id == order):
                    event = shop_events.purchase_event(
                        origin,
                        order_ref=order.name,
                        line_amount=order.currency_id.round(line.price_total),
                        product=facts[line.product_id.product_tmpl_id.id],
                    )
                    outbox._log_event(event)
        except Exception as error:  # an event never breaks a confirmation
            LOST.record("purchase", error)

    def _lost_demand_stored_origin(self):
        self.ensure_one()
        if not self.lost_demand_session_id:
            return None
        return shop_events.Origin(
            self.lost_demand_session_id,
            traffic=self.lost_demand_traffic or shop_events.HUMAN,
            run_id=self.lost_demand_run_id or "",
        )
