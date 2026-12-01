import json
import logging
import time

from odoo import api, fields, models

from .. import pipeline

_logger = logging.getLogger("spike42")


class SpikeEventOutbox(models.Model):
    _name = "spike.event.outbox"
    _description = "SPIKE 4.2 event outbox"
    _log_access = False

    event_id = fields.Char(required=True)
    payload = fields.Text(required=True)
    attempts = fields.Integer(default=0)
    next_attempt_at = fields.Datetime(required=True, default=fields.Datetime.now, index=True)

    @api.model
    def _cron_block(self):
        time.sleep(45)

    @api.model
    def _cron_flush(self):
        started = time.monotonic()
        while time.monotonic() - started < 50:
            self.env.cr.execute(
                "SELECT id, payload FROM spike_event_outbox WHERE next_attempt_at <= now() at time zone 'UTC'"
                " ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED",
                [pipeline.BATCH],
            )
            rows = self.env.cr.fetchall()
            if not rows:
                return
            try:
                final, retry = pipeline.send([json.loads(payload) for _id, payload in rows])
            except pipeline.ERRORS as error:
                _logger.warning("spike flush waits error=%s rows=%s", type(error).__name__, len(rows))
                return
            if final:
                self.env.cr.execute(
                    "DELETE FROM spike_event_outbox WHERE id = ANY(%s)", [[rows[i][0] for i in final]]
                )
            if retry:
                self.env.cr.execute(
                    "UPDATE spike_event_outbox SET attempts = attempts + 1, next_attempt_at ="
                    " (now() at time zone 'UTC') + interval '10 seconds' WHERE id = ANY(%s)",
                    [[rows[i][0] for i in retry]],
                )
            self.env["ir.cron"]._commit_progress(len(rows))
