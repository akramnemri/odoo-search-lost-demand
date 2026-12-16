"""Run the lost-demand job once. Runs INSIDE the Odoo container, in `odoo shell` (Task 6.4a).

`uv run shop scenario full-loop` sends this file on stdin, followed by the call `run_job(env)`. The job is the
one of the hourly cron and of "Run now" (`lost_demand.run._run_job`, models/lost_demand_run.py), with the
trigger "manual"; the shell runs it as the superuser, as the button does with `sudo()`, so the integration
user of the host tools needs no lost-demand manager rights. The run lock (`try_lock_for_update`) keeps it
apart from a cron run at the same time: then nothing is written and the result says `busy`.

`odoo shell` rolls back at the end unless the script commits (.odoo-src/odoo/cli/shell.py), so the run is
committed here. The last stdout line is `SHOP_RESULT <json>`.
"""

import json

RESULT_PREFIX = "SHOP_RESULT "

RUN_FIELDS = (
    "state",
    "error",
    "duration",
    "signal_count",
    "created_count",
    "reactivated_count",
    "resolved_count",
    "proposal_count",
    "no_vendor_count",
    "asked_for_count",
)


def run_job(env):
    # Imported here: the module is only importable once the shell's registry is loaded.
    from odoo.addons.website_sale_lost_demand.models.lost_demand_run import JobAlreadyRunning  # noqa: PLC0415

    try:
        run = env["lost_demand.run"].sudo()._run_job(trigger="manual")
    except JobAlreadyRunning:
        env.cr.rollback()
        print(RESULT_PREFIX + json.dumps({"busy": True}))
        return
    env.cr.commit()
    result = {"busy": False, "run_id": run.id}
    result.update({name: run[name] for name in RUN_FIELDS})
    result["window_start"] = str(run.window_start or "")
    result["window_end"] = str(run.window_end or "")
    print(RESULT_PREFIX + json.dumps(result))
