"""Lost-demand signals (Task 6.2, FR8): one record per gap, keyed by kind + key (the normalized query, or the
product template ID for out-of-stock demand), written only by the job (models/lost_demand_run.py).

States (docs/ai/02_CODING_STANDARDS.md §14): `active -> resolved` when the condition disappears for a full
window: a run no longer detects the signal and its last event (`last_seen`) is before that run's window. A
resolved signal detected again becomes active again. A signal not detected by the latest run but not yet
resolved keeps the values of its last detection, with `detected` off.
"""

from odoo import api, fields, models

from .lost_demand_run import to_odoo

KINDS = [
    ("zero_result_query", "Zero-result query"),
    ("unsatisfied_query", "Unsatisfied query"),
    ("out_of_stock_demand", "Out-of-stock demand"),
]


class LostDemandSignal(models.Model):
    _name = "lost_demand.signal"
    _description = "Lost-demand signal"
    _order = "state, value desc, id"
    _rec_name = "label"

    kind = fields.Selection(KINDS, required=True, readonly=True)
    key = fields.Char(required=True, readonly=True, help="Normalized query, or product template ID.")
    label = fields.Char(compute="_compute_label", string="Query or product")
    product_tmpl_id = fields.Many2one(
        "product.template", string="Product", readonly=True, ondelete="set null"
    )
    state = fields.Selection(
        [("active", "Active"), ("resolved", "Resolved")], default="active", required=True, readonly=True
    )
    detected = fields.Boolean(string="In the latest run", readonly=True, default=True)
    value = fields.Float(
        readonly=True,
        aggregator=None,  # a sum over signals of different queries or products means nothing
        help="Searches (zero-result), unsatisfied searches (unsatisfied query) or demand score "
        "(out-of-stock: 1 per view, 2 per click, 5 per add-to-cart) in the window of its last detection.",
    )
    sessions = fields.Integer(string="Distinct shoppers", readonly=True, aggregator=None)
    previous_value = fields.Float(string="Previous window", readonly=True, aggregator=None)
    trend = fields.Selection([("up", "Up"), ("flat", "Flat"), ("down", "Down")], readonly=True)
    first_seen = fields.Datetime(readonly=True)
    last_seen = fields.Datetime(readonly=True)
    details = fields.Json(readonly=True)
    first_run_id = fields.Many2one("lost_demand.run", string="First detected by", readonly=True)
    last_run_id = fields.Many2one("lost_demand.run", string="Last detected by", readonly=True)
    resolved_date = fields.Datetime(readonly=True)

    _kind_key_unique = models.Constraint("unique(kind, key)", "One signal per kind and key.")

    @api.depends("kind", "key", "product_tmpl_id")
    def _compute_label(self):
        for signal in self:
            if signal.kind == "out_of_stock_demand":
                signal.label = signal.product_tmpl_id.display_name or f"Product #{signal.key}"
            else:
                signal.label = signal.key

    @api.model
    def _upsert(self, run, detection):
        """Stores the signals of `detection` (lost_demand.detector._detect) for `run`, and resolves the active
        signals it no longer finds after a full window. Returns {"created", "reactivated", "resolved"}."""
        window_start = to_odoo(detection["window"]["start"])
        window_end = to_odoo(detection["window"]["end"])
        found = {(signal["kind"], signal["key"]): signal for signal in detection["signals"]}
        stored = {(signal.kind, signal.key): signal for signal in self.search([])}
        products = (
            self.env["product.template"]
            .browse(int(key) for kind, key in found if kind == "out_of_stock_demand" and key.isdigit())
            .exists()
        )
        counts = {"created": 0, "reactivated": 0, "resolved": 0}
        new_values = []
        for identity, signal in found.items():
            values = {
                "detected": True,
                "value": signal["value"],
                "sessions": signal["sessions"],
                "previous_value": signal["previous_value"],
                "trend": signal["trend"],
                "first_seen": to_odoo(signal["first_seen"]),
                "last_seen": to_odoo(signal["last_seen"]),
                "details": dict(signal["details"]),
                "last_run_id": run.id,
            }
            record = stored.get(identity)
            if record is None:
                kind, key = identity
                product = int(key) if kind == "out_of_stock_demand" and key.isdigit() else 0
                new_values.append(
                    {
                        **values,
                        "kind": kind,
                        "key": key,
                        "product_tmpl_id": product if product in products.ids else False,
                        "first_run_id": run.id,
                    }
                )
                continue
            if record.state == "resolved":
                values.update(state="active", resolved_date=False)
                counts["reactivated"] += 1
            record.write(values)
        self.create(new_values)
        counts["created"] = len(new_values)

        missing = self.browse(signal.id for identity, signal in stored.items() if identity not in found)
        missing.filtered("detected").write({"detected": False})
        expired = missing.filtered(
            lambda signal: signal.state == "active" and signal.last_seen < window_start
        )
        expired.write({"state": "resolved", "resolved_date": window_end})
        counts["resolved"] = len(expired)
        return counts
