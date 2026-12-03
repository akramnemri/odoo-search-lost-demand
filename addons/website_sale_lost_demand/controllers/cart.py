"""Cart events (Task 4.4, FR6): `add_to_cart` and `remove_from_cart` from the shop's cart routes.

Odoo 19.0 source (`.odoo-src/odoo/addons`), read before overriding:

- website_sale/controllers/cart.py, `Cart.add_to_cart()` (l.75, `/shop/cart/add`): creates the cart if
  needed (`website._create_cart()`), adds the product and its linked products (optional products, combo
  items) with `sale.order._cart_add()`, which may lower the quantity (stock) or update an existing line.
  `Cart.quick_add()` (l.277, `/shop/cart/quick_add`) calls `self.add_to_cart()`, so it goes through ours.
- `Cart.update_cart()` (l.336, `/shop/cart/update`): sets one line's quantity
  (`_cart_update_line_quantity()`); 0 or less deletes the line.
- `Cart.clear_cart()` (l.487, `/shop/cart/clear`): deletes every line.
- website_sale/controllers/reorder.py, `CustomerPortal.my_orders_reorder()` (l.18, `/my/orders/reorder`):
  adds a past order's lines through its own `Cart()` instance (l.39), the base class: our `add_to_cart`
  override does not run there, so the reorder route is wrapped too.

What we add, the same for each route: the cart's quantity per product (variant) is read before and after
`super()`, counting only lines that sell a product (no delivery, section or note line). Each product whose
quantity rose gives one `add_to_cart`, each whose quantity fell one `remove_from_cart`, with the size of the
change as `cart.quantity` (services/events.py `cart_changes`). What Odoo really did is what counts: a
quantity lowered for stock, a combo's items or a linked product are all seen. A route that raises (an
error answer) logs nothing: its transaction is rolled back, with the outbox rows.

The route also stores the request's session hash, traffic and run ID on the cart (`sale.order`): the
purchase events of its confirmation use them (models/sale_order.py).

Not counted (not a shopper's cart action): lines Odoo removes or merges by itself on the cart page
(inactive products, abandoned cart revival), or when a shopper logs in.

Any error while building the events is caught and counted (event_outbox `LOST`): the cart answer is sent.
"""

from odoo.addons.website_sale.controllers.cart import Cart
from odoo.addons.website_sale.controllers.reorder import CustomerPortal
from odoo.http import request, route

from ..models.event_outbox import LOST
from ..services import events as shop_events
from .main import event_origin


def _cart_snapshot():
    """(cart ID, {product ID: quantity}) of the current cart; (None, {}) when there is none. Never raises."""
    try:
        order = request.cart
        if not order:
            return None, {}
        return order.id, _quantities(order)
    except Exception as error:  # an event never breaks the cart
        LOST.record("cart", error)
        return None, {}


def _quantities(order):
    quantities = {}
    for line in order.order_line:
        if line._lost_demand_sells_product():
            product_id = line.product_id.id
            quantities[product_id] = quantities.get(product_id, 0.0) + line.product_uom_qty
    return quantities


def _cart_events(before):
    """Log the cart's changes since `before` (a `_cart_snapshot()`) and store the origin on the cart.
    Never raises."""
    try:
        order = request.cart
        if not order:
            return
        origin = event_origin()
        if origin is None:
            return
        order._lost_demand_origin_values(origin)
        cart_id, quantities = before
        changes = shop_events.cart_changes(quantities if cart_id == order.id else {}, _quantities(order))
        if not changes:
            return
        products = (
            request.env["product.product"].sudo().browse([product_id for product_id, _t, _q in changes])
        )
        # sudo: the event describes the product as the shop knows it (see the product index).
        facts = request.env["lost_demand.product.index"].sudo()._event_product_facts(products.product_tmpl_id)
        template_of = {product.id: product.product_tmpl_id.id for product in products}
        outbox = request.env["lost_demand.event.outbox"]
        for product_id, event_type, quantity in changes:
            outbox._log_event(
                shop_events.cart_event(
                    origin, event_type=event_type, quantity=quantity, product=facts[template_of[product_id]]
                )
            )
    except Exception as error:  # an event never breaks the cart
        LOST.record("cart", error)


class CartLostDemand(Cart):
    @route()
    def add_to_cart(self, product_template_id, product_id, quantity=1.0, **kwargs):
        before = _cart_snapshot()
        values = super().add_to_cart(product_template_id, product_id, quantity=quantity, **kwargs)
        _cart_events(before)
        return values

    @route()
    def update_cart(self, line_id, quantity, product_id=None, **kwargs):
        before = _cart_snapshot()
        values = super().update_cart(line_id, quantity, product_id=product_id, **kwargs)
        _cart_events(before)
        return values

    @route()
    def clear_cart(self):
        before = _cart_snapshot()
        values = super().clear_cart()
        _cart_events(before)
        return values


class CustomerPortalLostDemand(CustomerPortal):
    @route()
    def my_orders_reorder(self, order_id, access_token=None):
        before = _cart_snapshot()
        values = super().my_orders_reorder(order_id, access_token=access_token)
        _cart_events(before)
        return values
