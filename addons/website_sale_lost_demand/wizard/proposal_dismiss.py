"""Dismiss restock proposals with a reason (Task 6.3, FR9): opened by "Dismiss" on proposals to decide."""

from odoo import fields, models

from ..models.lost_demand_proposal import DISMISS_REASONS


class LostDemandProposalDismiss(models.TransientModel):
    _name = "lost_demand.proposal.dismiss"
    _description = "Dismiss restock proposals"

    proposal_ids = fields.Many2many("lost_demand.proposal", string="Proposals", required=True)
    reason = fields.Selection(DISMISS_REASONS, required=True)
    note = fields.Text()

    def action_dismiss(self):
        self.ensure_one()
        self.proposal_ids._dismiss(self.reason, self.note)
        return {"type": "ir.actions.act_window_close"}
