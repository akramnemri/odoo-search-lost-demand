"""Lost-demand job (Task 6.2, FR8): one `lost_demand.run` per execution, the signals it found stored as
`lost_demand.signal` records (models/lost_demand_signal.py).

The job asks `lost_demand.detector._detect()` (Task 6.1b) for the signals of the window ending now, then
upserts them in the same transaction: one record per kind + key, so running the same window again rewrites
the same values (idempotent). Then it proposes restocking for out-of-stock products without an open proposal
(Task 6.3, models/lost_demand_proposal.py): a second run makes no second proposal. Last, the queries that
found nothing useful and the out-of-stock products without a vendor become "customers asked for" entries
(Task 6.3b, models/lost_demand_asked_for.py).
A run is `running -> done | failed` (docs/ai/02_CODING_STANDARDS.md §14).

Run lock: one job at a time, the scheduled one or "Run now". The job takes a row lock on its own system
parameter (`LOCK_PARAMETER`, created by data/ir_cron_data.xml) with `try_lock_for_update()`
(.odoo-src/odoo/orm/models.py, `BaseModel.try_lock_for_update`: `FOR UPDATE SKIP LOCKED`); a second job
that finds the row locked records nothing and stops. The lock lasts until the transaction ends. Odoo's own
cron lock (`ir_cron.py`, `IrCron._acquire_one_job`) only stops the scheduler from running the same cron twice:
it does not see "Run now", so the job needs its own. No intermediate commit: the whole run is one transaction,
so a crash leaves nothing half written (the cron logs the error).
"""

import logging
import time
from datetime import UTC

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_datetime

from .lost_demand_detector import DetectionUnavailable

_logger = logging.getLogger(__name__)
LOCK_PARAMETER = "website_sale_lost_demand.lost_demand_job_lock"
MANAGER_GROUP = "website_sale_lost_demand.group_lost_demand_manager"


def to_odoo(moment):
    """An aware datetime as Odoo stores it: naive UTC."""
    return moment.astimezone(UTC).replace(tzinfo=None)


class JobAlreadyRunning(Exception):
    """Another lost-demand run holds the lock."""


class LostDemandRun(models.Model):
    _name = "lost_demand.run"
    _description = "Lost-demand run"
    _order = "id desc"

    name = fields.Char(compute="_compute_name")
    state = fields.Selection(
        [("running", "Running"), ("done", "Done"), ("failed", "Failed")],
        default="running",
        required=True,
        readonly=True,
    )
    trigger = fields.Selection(
        [("cron", "Scheduled"), ("manual", "Run now")], required=True, readonly=True, default="cron"
    )
    window_start = fields.Datetime(readonly=True)
    window_end = fields.Datetime(readonly=True)
    duration = fields.Float(string="Duration (s)", digits=(16, 2), readonly=True)
    settings = fields.Json(string="Thresholds", readonly=True)
    scanned = fields.Json(string="Read from Elasticsearch", readonly=True)
    signal_count = fields.Integer(string="Signals detected", readonly=True)
    created_count = fields.Integer(string="New", readonly=True)
    reactivated_count = fields.Integer(string="Active again", readonly=True)
    resolved_count = fields.Integer(string="Resolved", readonly=True)
    proposal_count = fields.Integer(string="Restock proposals", readonly=True)
    no_vendor_count = fields.Integer(
        string="Out of stock, no vendor",
        readonly=True,
        help='Out-of-stock products without a vendor: no proposal, a "customers asked for" entry instead.',
    )
    asked_for_count = fields.Integer(string="Asked for: new", readonly=True)
    asked_for_reopened_count = fields.Integer(
        string="Asked for: back",
        readonly=True,
        help="Handled entries detected again by this run (the demand came back): new again.",
    )
    error = fields.Text(readonly=True)

    @api.depends("window_end", "create_date")
    def _compute_name(self):
        for run in self:
            moment = run.window_end or run.create_date
            # in the user's time zone, like the date fields of the same form (tools/misc.py, format_datetime)
            when = format_datetime(run.env, moment, dt_format="short") if moment else ""
            run.name = run.env._("Run of %s", when) if moment else run.env._("New run")

    def action_run_now(self):
        """The "Run now" button of the runs list: shop managers and administrators run the job at once.
        Not `@api.model`: a list button sends the selected IDs (none here) as the first argument
        (.odoo-src/odoo/service/model.py, `call_kw`); `self` is then those records, unused."""
        if not (self.env.user.has_group(MANAGER_GROUP) or self.env.user.has_group("base.group_system")):
            raise AccessError(self.env._("Only shop managers can run the lost-demand job."))
        try:
            # sudo: the job writes signals, which nobody writes by hand (read-only for every group).
            run = self.sudo()._run_job(trigger="manual")
        except JobAlreadyRunning:
            raise UserError(
                self.env._("A lost-demand run is already in progress. Try again when it ends.")
            ) from None
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": run.id,
            "view_mode": "form",
            "target": "current",
        }

    @api.model
    def _cron_detect(self):
        """Scheduled action (data/ir_cron_data.xml, hourly)."""
        try:
            self._run_job(trigger="cron")
        except JobAlreadyRunning:
            _logger.info("Lost-demand job skipped: another run is in progress")

    @api.model
    def _run_job(self, trigger, end=None):
        """One run: lock, detect, upsert the signals. Returns the run; raises JobAlreadyRunning (nothing
        written) when another run holds the lock. An Elasticsearch failure gives a `failed` run and leaves the
        signals untouched."""
        lock = self.env["ir.config_parameter"].sudo().search([("key", "=", LOCK_PARAMETER)], limit=1)
        if not lock:  # removed by hand: recreate it (no lock for this run; the next ones have it)
            self.env["ir.config_parameter"].sudo().set_param(LOCK_PARAMETER, "row lock of the job, keep")
        elif not lock.try_lock_for_update():
            raise JobAlreadyRunning()
        started = time.monotonic()
        run = self.create({"trigger": trigger})
        try:
            detection = self.env["lost_demand.detector"]._detect(end=end)
        except DetectionUnavailable as error:
            run.write({"state": "failed", "error": str(error), "duration": time.monotonic() - started})
            return run
        counts = self.env["lost_demand.signal"]._upsert(run, detection)
        proposed = self.env["lost_demand.proposal"]._propose(run, detection)
        asked = self.env["lost_demand.asked_for"]._upsert(run, detection, proposed["no_vendor"])
        window = detection["window"]
        run.write(
            {
                "state": "done",
                "window_start": to_odoo(window["start"]),
                "window_end": to_odoo(window["end"]),
                "settings": detection["settings"],
                "scanned": detection["scanned"],
                "signal_count": len(detection["signals"]),
                "created_count": counts["created"],
                "reactivated_count": counts["reactivated"],
                "resolved_count": counts["resolved"],
                "proposal_count": proposed["proposals"],
                "no_vendor_count": len(proposed["no_vendor"]),
                "asked_for_count": asked["created"],
                "asked_for_reopened_count": asked["reopened"],
                "duration": time.monotonic() - started,
            }
        )
        return run
