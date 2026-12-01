from odoo import http
from odoo.addons.website_sale.controllers.main import WebsiteSale
from odoo.http import request

from .. import pipeline

TRIES = set()


def capture():
    headers = request.httprequest.headers
    variant = headers.get("X-Spike-Variant", "0")
    fault = headers.get("X-Spike-Fault", "")
    event = pipeline.build_event(headers.get("X-Spike-Run", "none"))
    if fault == "badtype":
        event["event"]["type"] = "nonsense"
    pipeline.log_event(request.env, variant, event, fault)
    if fault == "rollback":
        raise ValueError("spike: the page fails after logging")
    key = headers.get("X-Spike-Key", "")
    if fault == "retry" and key not in TRIES:
        TRIES.add(key)
        # a real serialization failure raised by PostgreSQL: the only kind that carries a pgcode
        request.env.cr.execute("DO $$ BEGIN RAISE EXCEPTION 'spike' USING ERRCODE = '40001'; END $$")
    return event


class SpikeShop(WebsiteSale):
    @http.route()
    def shop(self, *args, **kwargs):
        response = super().shop(*args, **kwargs)
        capture()
        return response

    @http.route()
    def product(self, *args, **kwargs):
        response = super().product(*args, **kwargs)
        capture()
        return response


class SpikeProbe(http.Controller):
    @http.route("/spike/event", type="http", auth="public", save_session=False)
    def event(self, **_kwargs):
        event = capture()
        return request.make_response(event["event"]["id"] + " " + event["@timestamp"] + " rw")

    @http.route("/spike/ro", type="http", auth="public", readonly=True, save_session=False)
    def ro(self, **_kwargs):
        event = capture()
        mode = "ro" if request.env.cr.readonly else "rw"
        return request.make_response(event["event"]["id"] + " " + event["@timestamp"] + " " + mode)
