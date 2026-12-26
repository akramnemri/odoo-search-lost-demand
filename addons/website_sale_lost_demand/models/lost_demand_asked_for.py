"""The "customers asked for" list (Task 6.3b, completed in Task 9.3, FR10): what shoppers asked for and the
shop could not give them, as a to-do list for the buyer.

Written by the lost-demand job (models/lost_demand_run.py), after the proposals:
- `query`: a normalized query with a zero-result or an unsatisfied signal in the run (one entry per query,
  even when both kinds were detected);
- `product`: an out-of-stock product without a vendor, which gets no restock proposal (Task 6.3).
An entry is keyed by kind + key (the query, or the product template ID), so the same window run twice changes
nothing. Each detection refreshes the numbers; an entry the latest run did not detect keeps its last values
with "In the latest run" off. No threshold of its own: those of the detection (Website settings) apply.

States (docs/ai/02_CODING_STANDARDS.md §14): `new -> handled | ignored`, `handled -> new`.
- Mark handled (buyer, wizard/asked_for_handle.py): says what was done (synonym, published, restocked, product
  created, other with a note).
- Ignore (buyer): final.
- Back to new: the buyer's "Reopen", or the job when a run whose window starts after the handling detects
  the entry again (the demand came back; events from before the handling never reopen it, as for dismissed
  proposals).

Candidates (Task 9.3): for a query, the products of the full catalog that match it best, unpublished and
sold-out ones included: the answer may already be in the catalog. Found by the shop's own search, for new and
reopened entries by the job and on demand by "Find products"; Elasticsearch down only means no candidates.

Actions that mark the entry handled by themselves (Task 9.3): "Add synonym" when the rule is saved, "Publish"
on a candidate, "Create product" when the product is saved (context key ASKED_FOR_KEY). Each needs the user's
own Odoo rights on synonyms or products; an entry never gives more.

Signals are the job's evidence (read-only); these entries are the buyer's work list. Nobody creates them by
hand.
"""

import logging

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from ..services.config import ConfigError
from ..services.es_client import DeadlineExceeded, describe_error
from ..services.lost_demand import trend
from ..services.product_index import PRODUCTS
from ..services.query_builder import (
    ES_TUNED,
    MalformedResponse,
    SearchFilters,
    build_search,
    clean_query,
    hit_ids,
)
from . import res_config_settings
from .lost_demand_run import to_odoo

_logger = logging.getLogger(__name__)
# Context key of the synonym and product forms opened from an entry: the entry their creation answers.
ASKED_FOR_KEY = "lost_demand_asked_for_id"
MAX_CANDIDATES = 5
JOB_CANDIDATE_ENTRIES = 50  # entries the job looks up in one run: the largest first
CANDIDATE_TIMEOUT_SECONDS = 5.0

QUERY_KINDS = ("zero_result_query", "unsatisfied_query")
PRODUCT_KIND = "out_of_stock_demand"
ACTIONS = [
    ("synonym", "Synonym added"),
    ("published", "Product published"),
    ("restocked", "Product restocked"),
    ("created", "Product created"),
    ("other", "Other (see note)"),
]


class LostDemandAskedFor(models.Model):
    _name = "lost_demand.asked_for"
    _description = "Customers asked for"
    _order = "state_order, last_seen desc, id desc"
    _rec_name = "label"

    kind = fields.Selection(
        [("query", "Search query"), ("product", "Product without vendor")], required=True, readonly=True
    )
    key = fields.Char(required=True, readonly=True, help="Normalized query, or product template ID.")
    label = fields.Char(compute="_compute_label", string="Asked for")
    product_tmpl_id = fields.Many2one(
        "product.template", string="Product", readonly=True, ondelete="set null"
    )
    candidate_ids = fields.Many2many(
        "product.template",
        "lost_demand_asked_for_candidate_rel",
        string="Products in the catalog",
        readonly=True,
        context={"active_test": False},
        help="Products of the full catalog that match the search best, unpublished and sold-out included.",
    )
    candidate_count = fields.Integer(
        string="Candidates", compute="_compute_candidate_count", store=True, aggregator=None
    )
    unpublished_candidate_count = fields.Integer(
        string="Not on the shop",
        compute="_compute_candidate_count",
        store=True,
        aggregator=None,
        help="Candidates that are not published: publishing one may be enough.",
    )
    signal_ids = fields.Many2many("lost_demand.signal", string="Signals", readonly=True)
    state = fields.Selection(
        [("new", "New"), ("handled", "Handled"), ("ignored", "Ignored")],
        default="new",
        required=True,
        readonly=True,
    )
    state_order = fields.Integer(compute="_compute_state_order", store=True)
    detected = fields.Boolean(string="In the latest run", readonly=True, default=True)
    value = fields.Float(
        string="Count",
        readonly=True,
        aggregator=None,  # counts of different queries or products do not add up
        help="Failed searches of the query (zero-result plus unsatisfied), or the demand score of the "
        "product (1 per view, 2 per click, 5 per add-to-cart), in the window of its last detection.",
    )
    previous_value = fields.Float(string="Previous window", readonly=True, aggregator=None)
    sessions = fields.Integer(
        string="Distinct shoppers",
        readonly=True,
        aggregator=None,
        help="The most distinct shoppers among its signals (shoppers of two signals may be the same).",
    )
    trend = fields.Selection([("up", "Up"), ("flat", "Flat"), ("down", "Down")], readonly=True)
    first_seen = fields.Datetime(readonly=True)
    last_seen = fields.Datetime(readonly=True)
    first_run_id = fields.Many2one("lost_demand.run", string="First detected by", readonly=True)
    last_run_id = fields.Many2one("lost_demand.run", string="Last detected by", readonly=True)
    action_taken = fields.Selection(ACTIONS, readonly=True)
    note = fields.Text(readonly=True)
    decided_by = fields.Many2one("res.users", readonly=True)
    decided_on = fields.Datetime(readonly=True)
    reopened_count = fields.Integer(
        string="Times back", readonly=True, aggregator=None, help="Times the demand came back after handling."
    )

    _kind_key_unique = models.Constraint("unique(kind, key)", "One entry per kind and key.")

    @api.depends("kind", "key", "product_tmpl_id")
    def _compute_label(self):
        for entry in self:
            if entry.kind == "product":
                entry.label = entry.product_tmpl_id.display_name or f"Product #{entry.key}"
            else:
                entry.label = entry.key

    @api.depends("state")
    def _compute_state_order(self):
        order = {"new": 1, "handled": 2, "ignored": 3}
        for entry in self:
            entry.state_order = order.get(entry.state, 9)

    @api.depends("candidate_ids", "candidate_ids.is_published")
    def _compute_candidate_count(self):
        for entry in self:
            entry.candidate_count = len(entry.candidate_ids)
            entry.unpublished_candidate_count = len(
                entry.candidate_ids.filtered(lambda product: not product.is_published)
            )

    # --- candidates in the full catalog (Task 9.3) ---

    def _find_candidates(self):
        """Look up the query entries of `self`; False when Elasticsearch could not answer (nothing raised)."""
        entries = self.filtered(lambda entry: entry.kind == "query" and clean_query(entry.key))
        if not entries:
            return True
        website = self.env["website"].search([], limit=1)
        filters = SearchFilters(website_id=website.id, published_only=False)
        bodies = [
            build_search(ES_TUNED, clean_query(entry.key), filters, MAX_CANDIDATES) for entry in entries
        ]

        def search(client):
            return [
                hit_ids(getattr(answer, "body", answer))
                for answer in (client.search(index=PRODUCTS.alias, body=body) for body in bodies)
            ]

        errors = (ConfigError, DeadlineExceeded, MalformedResponse)
        try:
            service = res_config_settings.get_es_service()
            errors = (*errors, *service.client_errors())
            found = service.admin_call(search, CANDIDATE_TIMEOUT_SECONDS)
        except errors as error:
            _logger.warning("No products looked up for the asked-for list: %s", describe_error(error))
            return False
        for entry, ids in zip(entries, found, strict=True):
            products = self.env["product.template"].browse(ids).exists()
            if products != entry.candidate_ids:
                entry.candidate_ids = [Command.set(products.ids)]
        return True

    def action_find_candidates(self):
        if not self:
            raise UserError(self.env._("Select the searches to look up."))
        if not self._find_candidates():
            raise UserError(self.env._("The search engine does not answer now. Try again in a minute."))

    # --- made by the job ---

    @api.model
    def _upsert(self, run, detection, no_vendor_ids):
        """Stores the entries of `run`: the query signals of `detection` (lost_demand.detector._detect) and
        the out-of-stock products of `no_vendor_ids` (no vendor, so no proposal).
        Returns {"created", "reopened"}."""
        band = detection["settings"].get("trend_band", 0.2)
        window_start = to_odoo(detection["window"]["start"])
        Signal = self.env["lost_demand.signal"]
        no_vendor_keys = {str(template_id) for template_id in no_vendor_ids}
        found = {}  # (kind, key) -> values
        for kind, kinds in (("query", QUERY_KINDS), ("product", (PRODUCT_KIND,))):
            wanted = [
                s
                for s in detection["signals"]
                if s["kind"] in kinds and (kind == "query" or s["key"] in no_vendor_keys)
            ]
            for signal in wanted:
                values = found.setdefault(
                    (kind, signal["key"]),
                    {"value": 0.0, "previous_value": 0.0, "sessions": 0, "first": [], "last": []},
                )
                values["value"] += signal["value"]
                values["previous_value"] += signal["previous_value"]
                values["sessions"] = max(values["sessions"], signal["sessions"])
                values["first"].append(to_odoo(signal["first_seen"]))
                values["last"].append(to_odoo(signal["last_seen"]))
            if wanted:
                signals = Signal.search(
                    [("kind", "in", list(kinds)), ("key", "in", [s["key"] for s in wanted])]
                )
                for signal in signals:
                    found[(kind, signal.key)].setdefault("signals", Signal)
                    found[(kind, signal.key)]["signals"] |= signal

        stored = {(entry.kind, entry.key): entry for entry in self.search([])}
        products = self.env["product.template"].browse(int(i) for i in no_vendor_ids).exists()
        counts = {"created": 0, "reopened": 0}
        new_values = []
        reopened = self.browse()
        for (kind, key), found_values in found.items():
            values = {
                "detected": True,
                "value": found_values["value"],
                "previous_value": found_values["previous_value"],
                "sessions": found_values["sessions"],
                "trend": trend(found_values["value"], found_values["previous_value"], band),
                "first_seen": min(found_values["first"]),
                "last_seen": max(found_values["last"]),
                "last_run_id": run.id,
            }
            signals = found_values.get("signals", Signal)
            entry = stored.get((kind, key))
            if entry is None:
                product = int(key) if kind == "product" and key.isdigit() else 0
                new_values.append(
                    {
                        **values,
                        "kind": kind,
                        "key": key,
                        "product_tmpl_id": product if product in products.ids else False,
                        "signal_ids": [Command.set(signals.ids)],
                        "first_run_id": run.id,
                    }
                )
                continue
            values["signal_ids"] = [Command.link(signal.id) for signal in signals]
            if entry.state == "handled" and entry.decided_on and entry.decided_on < window_start:
                values.update(state="new", reopened_count=entry.reopened_count + 1)
                counts["reopened"] += 1
                reopened |= entry
            entry.write(values)
        created = self.create(new_values)
        counts["created"] = len(new_values)
        wanted = (created | reopened).filtered(lambda entry: entry.kind == "query")
        wanted.sorted(key=lambda entry: (-entry.value, entry.key))[:JOB_CANDIDATE_ENTRIES]._find_candidates()
        missing = self.browse(entry.id for identity, entry in stored.items() if identity not in found)
        missing.filtered("detected").write({"detected": False})
        return counts

    # --- buyer's actions ---

    def _check_state(self, allowed, action):
        wrong = self.filtered(lambda entry: entry.state not in allowed)
        if wrong:
            raise UserError(
                self.env._(
                    "These entries cannot be %(action)s: %(names)s",
                    action=action,
                    names=", ".join(wrong.mapped("label")),
                )
            )

    def _decide(self, state, action_taken=False, note=False):
        self.write(
            {
                "state": state,
                "action_taken": action_taken,
                "note": note,
                "decided_by": self.env.uid,
                "decided_on": fields.Datetime.now(),
            }
        )

    def action_open_handle(self):
        if not self:
            raise UserError(self.env._("Select the entries to mark handled."))
        self._check_state({"new"}, self.env._("marked handled"))
        return {
            "type": "ir.actions.act_window",
            "res_model": "lost_demand.asked_for.handle",
            "name": self.env._("Mark handled"),
            "view_mode": "form",
            "target": "new",
            "context": {"default_entry_ids": self.ids},
        }

    def _handle(self, action_taken, note):
        self._check_state({"new"}, self.env._("marked handled"))
        if not action_taken:
            raise UserError(self.env._("Say what was done."))
        if action_taken == "other" and not (note or "").strip():
            raise UserError(self.env._("Say what was done in the note."))
        self._decide("handled", action_taken, note)

    def _open_form(self, model, name, context):
        self.ensure_one()
        self._check_state({"new"}, self.env._("handled"))
        return {
            "type": "ir.actions.act_window",
            "res_model": model,
            "name": name,
            "view_mode": "form",
            "target": "new" if model == "lost_demand.synonym" else "current",
            "context": {ASKED_FOR_KEY: self.id, **context},
        }

    def action_add_synonym(self):
        """The rule form with the shopper's words filled in; saving it marks this entry handled."""
        return self._open_form(
            "lost_demand.synonym",
            self.env._("Add synonym"),
            {"default_terms": self.key, "default_note": self.env._("Customers asked for: %s", self.key)},
        )

    def action_create_product(self):
        """The product form with the shopper's words as its name; saving it marks this entry handled."""
        return self._open_form(
            "product.template",
            self.env._("Create product"),
            {"default_name": self.key, "default_type": "consu", "default_is_storable": True},
        )

    @api.model
    def _answered_by(self, action_taken, record):
        """A synonym or product was created from an entry's form: mark that entry handled. Only the entry
        named by the context, only while it is new; sudo is not used, so the user must be a buyer."""
        entry = self.browse(self.env.context.get(ASKED_FOR_KEY)).exists()
        if entry and entry.state == "new" and entry.has_access("write"):
            entry._handle(action_taken, record.display_name)

    def action_ignore(self):
        if not self:
            raise UserError(self.env._("Select the entries to ignore."))
        self._check_state({"new"}, self.env._("ignored"))
        self._decide("ignored")

    def action_reopen(self):
        if not self:
            raise UserError(self.env._("Select the entries to reopen."))
        self._check_state({"handled"}, self.env._("reopened"))
        self.write({"state": "new"})
