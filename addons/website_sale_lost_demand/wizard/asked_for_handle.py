"""Mark "customers asked for" entries handled (Task 6.3b): opened by "Mark handled" on new entries; says what
was done (a note is needed for "Other")."""

from odoo import fields, models

from ..models.lost_demand_asked_for import ACTIONS


class LostDemandAskedForHandle(models.TransientModel):
    _name = "lost_demand.asked_for.handle"
    _description = "Mark customers-asked-for entries handled"

    entry_ids = fields.Many2many("lost_demand.asked_for", string="Entries", required=True)
    action_taken = fields.Selection(ACTIONS, string="What was done", required=True)
    note = fields.Text()

    def action_handle(self):
        self.ensure_one()
        self.entry_ids._handle(self.action_taken, self.note)
        return {"type": "ir.actions.act_window_close"}
