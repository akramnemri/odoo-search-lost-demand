"""Restock proposals (Task 6.3, FR9): out-of-stock demand becomes a proposal the buyer approves or dismisses.

The lost-demand job (models/lost_demand_run.py) makes one draft per out-of-stock signal of its run, unless the
product already has an open proposal (see `is_open`) or one dismissed within the run's window; products
without a vendor get none (counted on the run; they become "customers asked for" entries, Task 6.3b). The
suggested quantity is the rule of services/restock.py (04 §8.3).

States (docs/ai/02_CODING_STANDARDS.md §14): `draft -> approved -> ordered`, `draft -> dismissed`.
- Approve (buyer): the product goes on a **draft** RFQ of its vendor; an RFQ this module made (Origin
  "Lost demand", still a draft) is extended, never one a buyer drafts by hand. Nothing is ever confirmed here.
- `ordered` follows the RFQ: when the buyer confirms it in Purchase, the proposal is ordered (computed from
  the order's state, no override of `purchase.order`).
- Dismiss (buyer): with a reason (wizard/proposal_dismiss.py).

Odoo 19.0 source read (.odoo-src/odoo/addons):
- product/models/product_product.py `ProductProduct._select_seller` (l.1067): the vendor line;
  `quantity=None` skips its minimum-quantity filter (`_get_filtered_sellers`), so the minimum is read from it;
- purchase/models/purchase_order_line.py `PurchaseOrderLine._prepare_purchase_order_line` (l.690): the values
  of an RFQ line (vendor price, taxes, description, planned date) for a product, quantity, vendor and order;
- purchase/models/purchase_order.py `PurchaseOrder.state` (l.105): draft, sent, to approve, purchase, cancel;
  purchase/models/purchase_order_line.py `qty_received` (l.72, stored).
"""

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import restock
from .lost_demand_run import to_odoo

ORIGIN = "Lost demand"
DISMISS_REASONS = [
    ("stock_coming", "Stock is already on its way"),
    ("discontinued", "Product discontinued"),
    ("vendor", "The vendor cannot supply it"),
    ("demand", "Demand not credible (tests, bots)"),
    ("other", "Other (see note)"),
]


class LostDemandProposal(models.Model):
    _name = "lost_demand.proposal"
    _description = "Restock proposal"
    _order = "state_order, partner_id, id desc"
    _rec_name = "product_tmpl_id"

    product_tmpl_id = fields.Many2one("product.template", string="Product", required=True, readonly=True)
    product_id = fields.Many2one("product.product", string="Variant", required=True, readonly=True)
    partner_id = fields.Many2one("res.partner", string="Vendor", required=True, readonly=True)
    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, default=lambda self: self.env.company
    )
    signal_id = fields.Many2one("lost_demand.signal", string="Signal", readonly=True, ondelete="set null")
    run_id = fields.Many2one("lost_demand.run", string="Proposed by", readonly=True, ondelete="set null")
    add_to_cart = fields.Float(
        string="Add-to-cart attempts", readonly=True, help="In the detection window.", aggregator=None
    )
    window_days = fields.Integer(string="Window (days)", readonly=True, aggregator=None)
    vendor_min_qty = fields.Float(string="Vendor minimum", readonly=True, aggregator=None)
    suggested_qty = fields.Float(
        string="Suggested quantity", readonly=True, help=restock.EXPLANATION, aggregator=None
    )
    product_qty = fields.Float(
        string="Quantity",
        required=True,
        help="What goes on the RFQ; change it before approving.",
        aggregator=None,  # quantities of different products do not add up
    )
    decision = fields.Selection(
        [("draft", "To decide"), ("approved", "Approved"), ("dismissed", "Dismissed")],
        default="draft",
        required=True,
        readonly=True,
    )
    state = fields.Selection(
        [("draft", "Draft"), ("approved", "Approved"), ("ordered", "Ordered"), ("dismissed", "Dismissed")],
        compute="_compute_state",
        store=True,
    )
    state_order = fields.Integer(compute="_compute_state", store=True)
    is_open = fields.Boolean(
        string="Open",
        compute="_compute_is_open",
        store=True,
        help="Blocks a new proposal for the same product: to decide, approved, or ordered and not received "
        "yet (an RFQ cancelled or its line removed closes it).",
    )
    purchase_line_id = fields.Many2one(
        "purchase.order.line", string="RFQ line", readonly=True, ondelete="set null"
    )
    order_id = fields.Many2one(related="purchase_line_id.order_id", string="RFQ")
    order_state = fields.Selection(related="purchase_line_id.order_id.state", string="RFQ status")
    dismiss_reason = fields.Selection(DISMISS_REASONS, readonly=True)
    dismiss_note = fields.Text(readonly=True)
    decided_by = fields.Many2one("res.users", readonly=True)
    decided_on = fields.Datetime(readonly=True)

    _quantity_positive = models.Constraint("CHECK(product_qty > 0)", "The quantity must be above 0.")

    @api.depends("decision", "purchase_line_id.order_id.state")
    def _compute_state(self):
        order = {"draft": 1, "approved": 2, "ordered": 3, "dismissed": 4}
        for proposal in self:
            state = proposal.decision
            if state == "approved" and proposal.purchase_line_id.order_id.state == "purchase":
                state = "ordered"
            proposal.state = state
            proposal.state_order = order[state]

    @api.depends("state", "purchase_line_id", "purchase_line_id.qty_received", "purchase_line_id.product_qty")
    def _compute_is_open(self):
        for proposal in self:
            line = proposal.purchase_line_id
            if proposal.state == "draft":
                proposal.is_open = True
            elif proposal.state == "approved":
                proposal.is_open = bool(line) and line.order_id.state != "cancel"
            elif proposal.state == "ordered":
                proposal.is_open = line.qty_received < line.product_qty
            else:
                proposal.is_open = False

    # --- made by the job ---

    @api.model
    def _propose(self, run, detection):
        """Draft proposals for the out-of-stock signals of `detection` (lost_demand.detector._detect), stored
        by `run`. Returns {"proposals": made, "no_vendor": IDs of the product templates skipped for want of a
        vendor}."""
        window_days = detection["settings"]["window_days"]
        keys = [
            s["key"]
            for s in detection["signals"]
            if s["kind"] == "out_of_stock_demand" and s["key"].isdigit()
        ]
        templates = self.env["product.template"].browse(int(key) for key in keys).exists()
        # No new proposal while one is open, nor for one window after a dismissal (supervisor, 2026-12-16):
        # otherwise the hourly job would propose a dismissed product again at once.
        window_start = to_odoo(detection["window"]["start"])
        busy = set(
            self.search(
                [
                    ("product_tmpl_id", "in", templates.ids),
                    "|",
                    ("is_open", "=", True),
                    "&",
                    ("state", "=", "dismissed"),
                    ("decided_on", ">=", window_start),
                ]
            ).product_tmpl_id.ids
        )
        signals = {
            int(signal.key): signal
            for signal in self.env["lost_demand.signal"].search(
                [("kind", "=", "out_of_stock_demand"), ("key", "in", keys)]
            )
        }
        adds = {
            int(s["key"]): s["details"].get("add_to_cart", 0.0)
            for s in detection["signals"]
            if s["kind"] == "out_of_stock_demand" and s["key"].isdigit()
        }
        values, no_vendor = [], []
        for template in templates:
            if template.id in busy:
                continue
            product = template.product_variant_id
            seller = product._select_seller(quantity=None)
            if not seller:
                no_vendor.append(template.id)
                continue
            suggested = restock.suggested_quantity(adds.get(template.id, 0.0), window_days, seller.min_qty)
            values.append(
                {
                    "product_tmpl_id": template.id,
                    "product_id": product.id,
                    "partner_id": seller.partner_id.id,
                    "signal_id": signals.get(template.id, self.env["lost_demand.signal"]).id,
                    "run_id": run.id,
                    "add_to_cart": adds.get(template.id, 0.0),
                    "window_days": window_days,
                    "vendor_min_qty": seller.min_qty,
                    "suggested_qty": suggested,
                    "product_qty": suggested,
                }
            )
        self.create(values)
        return {"proposals": len(values), "no_vendor": no_vendor}

    # --- buyer's actions ---

    def _check_draft(self, action):
        wrong = self.filtered(lambda proposal: proposal.state != "draft")
        if wrong:
            raise UserError(
                self.env._(
                    "Only proposals to decide can be %(action)s: %(names)s",
                    action=action,
                    names=", ".join(wrong.mapped("product_tmpl_id.display_name")),
                )
            )

    def action_approve(self):
        """Puts each proposal on a draft RFQ of its vendor (one per vendor), never confirms it.
        Returns the RFQs."""
        if not self:
            raise UserError(self.env._("Select the proposals to approve."))
        self._check_draft(self.env._("approved"))
        Order = self.env["purchase.order"]
        Line = self.env["purchase.order.line"]
        orders = Order
        for (vendor, company), proposals in self.grouped(lambda p: (p.partner_id, p.company_id)).items():
            order = Order.search(
                [
                    ("partner_id", "=", vendor.id),
                    ("company_id", "=", company.id),
                    ("state", "=", "draft"),
                    ("origin", "=", ORIGIN),
                ],
                order="id desc",
                limit=1,
            ) or Order.create({"partner_id": vendor.id, "company_id": company.id, "origin": ORIGIN})
            orders |= order
            for proposal in proposals:
                line = order.order_line.filtered(lambda line, p=proposal: line.product_id == p.product_id)[:1]
                if line:  # already on this draft RFQ (an earlier proposal, now closed): add to it
                    line.product_qty += proposal.product_qty
                else:
                    line = Line.create(
                        Line._prepare_purchase_order_line(
                            proposal.product_id,
                            proposal.product_qty,
                            proposal.product_id.uom_id,
                            company,
                            vendor,
                            order,
                        )
                    )
                proposal.write(
                    {
                        "decision": "approved",
                        "purchase_line_id": line.id,
                        "decided_by": self.env.uid,
                        "decided_on": fields.Datetime.now(),
                    }
                )
        return {
            "type": "ir.actions.act_window",
            "res_model": "purchase.order",
            "name": self.env._("Draft RFQs"),
            "domain": [("id", "in", orders.ids)],
            "view_mode": "list,form",
            "res_id": orders.id if len(orders) == 1 else False,
            "views": [(False, "form")] if len(orders) == 1 else [(False, "list"), (False, "form")],
        }

    def action_open_dismiss(self):
        if not self:
            raise UserError(self.env._("Select the proposals to dismiss."))
        self._check_draft(self.env._("dismissed"))
        return {
            "type": "ir.actions.act_window",
            "res_model": "lost_demand.proposal.dismiss",
            "name": self.env._("Dismiss proposals"),
            "view_mode": "form",
            "target": "new",
            "context": {"default_proposal_ids": self.ids},
        }

    def _dismiss(self, reason, note):
        self._check_draft(self.env._("dismissed"))
        if reason == "other" and not (note or "").strip():
            raise UserError(self.env._("Say why in the note."))
        self.write(
            {
                "decision": "dismissed",
                "dismiss_reason": reason,
                "dismiss_note": note,
                "decided_by": self.env.uid,
                "decided_on": fields.Datetime.now(),
            }
        )
