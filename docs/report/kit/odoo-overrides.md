# Odoo extension points: what we inherit, what Odoo does, what we add

For the report and the presentation. Odoo 19.0 Community core is never modified (hard rule): everything
below lives in `addons/website_sale_lost_demand/` and works through Odoo's inheritance (`_inherit` on a model,
`inherit_id` on a view). Each Odoo method was read in `.odoo-src/odoo/` (Odoo `19.0.post20261015`) before it was
overridden; the path and line are given so a reader can check the original.

Three patterns only:

- **Extend and call `super()` first.** Every override lets Odoo do its full job, then adds one small step.
  If our step were removed, Odoo would behave exactly as before.
- **Add, don't replace.** New fields, new models, new view blocks.
- **Replace with Odoo as the fallback** (Task 3.3 only, the shop search): our code answers instead of Odoo's,
  and `super()` — Odoo's own search — runs whenever ours cannot (Elasticsearch down, slow, refusing). The only
  place where an Odoo method is deliberately not called on the normal path; the reason is written in the code.

Updated at every task that adds or changes an extension point (rule in `CLAUDE.md`).

## Summary

| Task | Odoo model or view | Odoo method or element | Kind | What we add |
|---|---|---|---|---|
| 1.3 | `res.config.settings` | form view of the Website settings | view inheritance (`xpath`) | read-only Elasticsearch status block |
| 1.3 | `res.config.settings` | — (new computed fields, no method overridden) | fields | cluster reachable, version, license, health, circuit state |
| 2.4a | `product.template` | — (new field) | field | `brand` |
| 2.4a | `product.template` form view | `categ_id` field | view inheritance | `brand` next to the category |
| 3.1 | `res.config.settings` | — (new fields and a button action) | fields + action | product index status, "Rebuild product index" |
| 3.2 | `product.template` | `create`, `write`, `unlink` | override (`super()` first) | changed product IDs go to the outbox |
| 3.2 | `product.product` | `create`, `write`, `unlink` | override (`super()` first) | variant changes reach their template's document |
| 3.2 | `product.public.category` | `write`, `unlink` | override (`super()` first) | a renamed or deleted category reindexes its products |
| 3.2 | `stock.quant` | `_update_available_quantity` | override (`super()` first) | every stock or reservation change reindexes the product |
| 3.2 | `ir.cron` | — (new record) | data | scheduled action "sync product changes to Elasticsearch" |
| 3.2 | `res.config.settings` | — (new fields) | fields | outbox backlog: waiting, refused, oldest |
| 3.3 | `WebsiteSale` controller (`/shop`) | `_shop_lookup_products` | replace, `super()` as fallback | Elasticsearch ranks; Odoo filters with its own domain and keeps the order |
| 3.3 | `WebsiteSale` controller (`/shop`) | `_get_shop_domain` | override (`super()` called, then narrowed) | categories, attributes and price range describe the products Elasticsearch found |
| 3.6 | `lost_demand.synonym` (new model) | — (new model, views, menu under Website › Configuration) | model + views | search synonyms managed by administrators; changes trigger the sync job |
| 3.6 | `res.config.settings` | — (new fields and an action button) | fields + view block | synonym rule count, sync state, "Manage synonyms" |

| 9.1 | `Website` controller | `autocomplete` | override, `super()` renders | popular searches and typo-tolerant products in the search bar |
| 9.1 | `website` | `_search_exact` | override (`super()` when we have no answer) | Odoo's suggestions keep Elasticsearch's order |
| 9.2 | `WebsiteSale` controller | `_shop_get_query_url_kwargs`, `_get_search_options`, `_get_additional_shop_values` | override (`super()` first) | brand and stock filters in the links, the filter domain and the page |
| 9.2 | `product.template` | `_search_get_detail` | override (`super()` first) | Odoo checks the brand itself, and the stock when it answers |
| 9.2 | `website_sale.products` | page header | view inheritance | the bar of filters with counts |
| 9.3 | `product.template` | — (new method) | method | "Publish" from a "customers asked for" entry |

New models (ours, not inherited): `lost_demand.product.index` (abstract: reads products, full rebuild) and
`lost_demand.index.queue` (the outbox).

## Task 3.2 — incremental product sync (FR1)

Goal: a product, price, publication or stock change is searchable within 60 s. Odoo has no "product changed"
event, so the module hooks the few methods every such change goes through and writes the product's ID to an
outbox table **in the same transaction** (if Odoo rolls the change back, the outbox row disappears with it).

### `product.template.create` / `write` / `unlink`

- Odoo: `odoo/addons/product/models/product_template.py`, `ProductTemplate.create` (line 568) creates the
  templates and their variants; `write` (line 585) saves field values and keeps variants consistent. `unlink` is
  the ORM's generic delete. Publishing a product is a `write` of `is_published`
  (`odoo/addons/website/models/mixins.py`, `WebsitePublishedMixin.write`, line 246); archiving is a `write` of
  `active`.
- We add (`models/product_template.py`):

```python
def write(self, vals):
    result = super().write(vals)  # Odoo saves the product as usual
    if INDEXED_TEMPLATE_FIELDS.intersection(vals):  # name, price, brand, categories, published, active, ...
        self.env["lost_demand.index.queue"]._enqueue(self.ids)
    return result
```

`create` enqueues the new IDs; `unlink` reads the IDs *before* `super()` (they are gone afterwards) and enqueues
them, so the sync deletes their documents. A write that touches no indexed field (an internal note, a weight)
queues nothing.

### `product.product.create` / `write` / `unlink`

- Odoo: `odoo/addons/product/models/product_product.py`; `unlink` (line 714) also deletes the template when its
  last variant goes (then our template `unlink` runs too).
- We add: the variant's template ID goes to the outbox on create, on unlink, and on a write of `active`,
  `default_code` or `product_tmpl_id`.

### `product.public.category.write` / `unlink`

- Odoo: `odoo/addons/website_sale/models/product_public_category.py` (ORM `write` / `unlink`).
- We add: the index stores category names, so renaming or deleting a category enqueues every product in it.

### `stock.quant._update_available_quantity` — the stock funnel

- Odoo: `odoo/addons/stock/models/stock_quant.py`, line 1038. It is the single place where a quant's on-hand or
  reserved quantity changes. Checked call paths:
  - inventory adjustment: `stock.quant._apply_inventory` (line 996) → `stock.move._action_done` →
    `stock.move.line._action_done` → `_update_available_quantity` (`stock_move_line.py`, lines 416 and 424);
  - delivery or receipt validated: the same `_action_done` path;
  - edit of a done move line: `stock.move.line._synchronize_quant` (line 733) → `_update_available_quantity`;
  - reservation (a confirmed sale order): `_update_reserved_quantity` (line 1108) → `_update_available_quantity`.
- We add (`models/stock_quant.py`):

```python
@api.model
def _update_available_quantity(self, product_id, location_id, *args, **kwargs):
    result = super()._update_available_quantity(product_id, location_id, *args, **kwargs)
    self.env["lost_demand.index.queue"]._enqueue(product_id.product_tmpl_id.ids)
    return result
```

Why reservations count: the shop decides "Out of Stock" from the **free** quantity (on hand minus reserved) in
the website's warehouse (`odoo/addons/website_sale_stock/models/website.py`, `_get_product_available_qty`), not
from the on-hand quantity. The index therefore stores `free_qty` (definition version 2); version 1 (Task 3.1)
stored `qty_available` and would have kept a product "in stock" after customers had reserved all of it.

### What `_enqueue` does (and why it is safe in a shopper's request)

`_enqueue` only adds IDs to a Python set kept on the transaction (`cr.precommit.data`). One pre-commit callback
(`odoo/sql_db.py`, `BaseCursor.flush` runs `precommit` before every commit) writes one outbox row per product and
calls `ir.cron._trigger()` (`odoo/addons/base/models/ir_cron.py`, line 735), which creates a trigger row and,
after the commit, wakes a cron worker with PostgreSQL `NOTIFY`. Nothing in a hook calls Elasticsearch, waits,
or can raise: a checkout that reserves stock never depends on the search engine.

### Odoo APIs we use without overriding them

| API | Where | Used for |
|---|---|---|
| `ir.cron._trigger()` | `base/models/ir_cron.py:735` | run the sync job now, not at its next minute |
| `ir.cron._commit_progress()` | `base/models/ir_cron.py:846` | commit after each batch of 500; "remaining" makes Odoo run the job again at once |
| `ProductProduct.free_qty` with context `warehouse_id` | `stock/models/product.py:77` | the quantity the shop sells from |
| `cr.precommit` | `odoo/sql_db.py:176` | write outbox rows in the same transaction, once per product |
| `Registry.cursor()` | `odoo/orm/registry.py:1193` | the rebuild's lock and reading transactions |

### A trap found by the tests

The sync job's method was first called `_flush`. Every Odoo model already has `BaseModel._flush()` (it writes
pending ORM changes to SQL), so the outbox model's searches started the sync job recursively. The method is now
`_send_to_index`. Lesson for the report: in an inheritance-based framework, a new private method name must be
checked against the base classes (`odoo/orm/models.py`) as well.

## Task 3.3 — shop search through Elasticsearch, with fallback (FR1–FR3)

Goal: `/shop?search=...` is answered by Elasticsearch (stemming, synonyms, typo tolerance, relevance order,
in-stock first), while everything else on the page — what a shopper may see, pages, totals, the category and
attribute filters, prices — stays Odoo's. Code: `controllers/main.py` (class `WebsiteSaleLostDemand`, inherits
`odoo.addons.website_sale.controllers.main.WebsiteSale`), `services/query_builder.py`, `services/shop_search.py`.

### How Odoo 19 builds a shop search page

`WebsiteSale.shop()` (`website_sale/controllers/main.py:285`) calls, in this order:

1. `_shop_lookup_products()` (line 239) → `website._search_with_fuzzy("products_only", ...)`
   (`website/models/website.py:2052`) → `product.template._search_get_detail()`
   (`website_sale/models/product_template.py:873`) gives the base domain (`website.sale_product_domain()`:
   sellable, website, company, and for visitors published; plus category, tags, price, attributes), and
   `_search_fetch()` (`website/models/mixins.py:380`) adds "every word `ilike` the name, reference or
   descriptions" and sorts by the shop order (`_get_search_order()`, line 149). If nothing matches, one similar
   word is tried. It returns `(similar word, count, products)`.
2. `_get_shop_domain()` (line 158) — the same filters (without tags and price) with the words — for the price
   range (line 383), the category list (line 426) and the attribute filters (line 478).
3. The pager slices the products **in their order** (`search_product[offset:offset + ppg]`, line 467).

### `_shop_lookup_products` — replaced, with Odoo as the fallback

```python
def _shop_lookup_products(self, options, post, search, website):
    choice = choose_engine(request.httprequest.headers, load_test_key(os.environ))
    text = clean_query(search)
    if not text or choice.engine == ODOO:
        return self._lost_demand_native(...)  # super(): category browsing stays Odoo's
    try:
        hits = search_template_ids(es_service(), "shop-products", choice.engine, text, filters, 1000)
    except (EsUnavailable, ConfigError, MalformedResponse):
        return self._lost_demand_native(...)  # super(): Odoo's native search
    products = self._lost_demand_products(hits.ids, options, post, website)
    return False, len(products), products  # no "similar word": Elasticsearch's answer is final
```

`_lost_demand_products` re-filters Elasticsearch's IDs with **Odoo's own base domain**, taken from
`product.template._search_get_detail()` — the very filters the native search uses — as the shopper (same access
rules), then restores Elasticsearch's order (or applies the sort the shopper picked in the sort menu):

```python
domain = Domain.AND(detail["base_domain"]) & Domain("id", "in", ranked_ids)
allowed = Product.search(domain)
return allowed.sorted(key=lambda product: rank[product.id])
```

So Elasticsearch decides the **order**, Odoo decides what **may be shown**: a product unpublished in Odoo but
still marked published in the index (for up to the sync delay) is never shown.

### `_get_shop_domain` — `super()` without the words, limited to the products found

```python
without_words = super()._get_shop_domain("", category, attribute_value_dict, search_in_description)
return without_words & Domain("id", "in", list(outcome.hit_ids))
```

Without it, a query Odoo's words cannot match (a typo, a plural, a brand) would show products but an empty
category list and no attribute filters. Used only when Elasticsearch answered this request's search.

### Fallback and timeouts

`EsClient.guarded()` (Task 1.3): a hard 500 ms deadline that includes the DNS lookup (calls run in a worker
pool; shopper searches have their own 8 workers since Task 3.3), and a circuit breaker (3 failures → open for
30 s → one trial). Elasticsearch down, slow, refusing, the circuit open, missing settings or an answer of the
wrong shape: `super()` answers. A warning is logged once per breaker opening.

### Odoo APIs we use without overriding them

| API | Where | Used for |
|---|---|---|
| `product.template._search_get_detail()` | `website_sale/models/product_template.py:873` | Odoo's own shop filters for the re-filter |
| `WebsiteSale._get_search_order()` | `website_sale/controllers/main.py:149` | the sort the shopper picked |
| `request.future_response.headers` | `odoo/http.py:1777`, injected at line 2456 | `X-Lost-Demand-Engine-Used` (evaluation requests only) |
| `child_of` on `product.public.category` | ORM | the selected category's subcategories, for Elasticsearch's filter |

Not changed: category pages without search text stay Odoo's. The search bar is Task 9.1 (below).

## Task 3.6 — synonyms managed in Odoo (FR2)

No Odoo method is overridden: Task 3.6 **adds** a model and plugs into Odoo's own mechanisms.

- **New model `lost_demand.synonym`** (`models/synonym.py`): `terms`, `rule_type` (same meaning / one-way),
  `targets`, `active`, `note`, computed `search_line` (the exact line sent). Validation with `@api.constrains`
  raising `ValidationError` (Odoo's standard way to refuse a save with a message). `create`, `write` and `unlink`
  call `super()` first, then register a **pre-commit callback** (`cr.precommit`, `odoo/sql_db.py`) that triggers the
  product sync job (`ir.cron._trigger()`, `base/models/ir_cron.py:735`) — the same pattern as the product outbox of
  Task 3.2, so nothing calls Elasticsearch inside the administrator's save, and a rolled-back save triggers nothing.
- **The sync** runs inside our existing scheduled action (`lost_demand.index.queue._cron_send_to_index`): synonyms
  first (they do not depend on the product index), then product changes. It never raises (Odoo deactivates a cron
  job that keeps failing) and stores its last state in an `ir.config_parameter`.
- **Views**: list, form and search views, an `ir.actions.act_window` and a `menuitem` under
  `website.menu_website_global_configuration` (`website/views/res_config_settings_views.xml:251`), restricted to
  `base.group_system`; access rights in `ir.model.access.csv`.
- **Data**: 20 starting rules in `data/lost_demand_synonym_data.xml` with `noupdate="1"`, so a module upgrade never
  overwrites the administrator's edits.
- **Settings**: two computed fields on `res.config.settings` and a button of type `action` to the synonyms list.

The ranking side (typed words, then synonyms, then the rest) is in our query code, not in Odoo: see
`services/query_builder.py` (`_ranked_by_tier`) and ADR-021. The rules the shop search needs come from
`lost_demand.synonym._active_rules()` (Odoo's registry cache, `tools.ormcache`, cleared by every change).
The scheduled job acts only in the shop's own database (`serves_the_shop`): Odoo's server runs the jobs of
every database it owns (`odoo/service/server.py`, `cron_database_list`).

## Follow-up of Task 6.3 — crons of the test database (no Odoo code)

No Odoo method or view inherited, module version unchanged. What Odoo does (19.0 source):
`odoo/service/server.py:99-100` `cron_database_list()` returns `config['db_name'] or list_dbs(True)`;
`odoo/service/db.py:445-464` `list_dbs(force=True)` lists every database of the PostgreSQL user, and `dbfilter`
is applied only to web requests (`odoo/http.py:389`, `db_filter`). `odoo/addons/base/models/ir_cron.py:187-206`
and `:255-274` skip a database only while a module is being installed or upgraded, so a database's crons start
as soon as its install commits. `odoo/cli/server.py:101-105` creates and initializes a missing `db_name` at start.
What we add, outside Odoo: `docker/odoo/server_database.py`, called by `docker/odoo/entrypoint.sh`, appends
`--database <ODOO_DB_NAME>` to the development server's command once that database exists and `base` is
installed, and `--max-cron-threads=0` before (never a blank auto-created database; the CI has no shop
database); `shop db create` and `reset` restart odoo at the end; `tools/shoptools/moduletest.py`
(`require_isolated_server`) refuses `shop test module` when the server has neither.

## Task 4.1 — event data stream

No Odoo code: no method or view inherited, module version unchanged (19.0.0.6.0).

## Task 4.2 — event pipeline spike (decision only)

No module code: the spike ran on branch `spike/event-pipeline` (never merged). What Task 4.3 will use, read in
Odoo 19.0 (details and line numbers in `docs/report/notes/spike-4.2-event-pipeline.md`):

- **`cr.precommit`** (`odoo/sql_db.py`, `BaseCursor.flush`): the event row is written just before the request's
  commit, inside a **savepoint** (`sql_db.py` `Savepoint`), so a failing write is undone alone and the page goes on.
- **`cr.postcommit`** (`Cursor.commit`): after the commit, a background thread is woken; it opens its own cursor
  (`orm/registry.py` `Registry.cursor`) and calls **`ir.cron._trigger()`** (`base/models/ir_cron.py:735`) only if no
  trigger waits. Odoo's `retrying` (`service/model.py:160`) runs the post-commit callbacks before the response.
- **Odoo's job runner**: a woken job runs within about a second (`_process_jobs_loop`, `_acquire_one_job` with `FOR
  NO KEY UPDATE SKIP LOCKED`); without a wake-up it waits for the next minute (`service/server.py`,
  `SLEEP_INTERVAL = 60`). Two job workers by default: long jobs hold events back.
- **Read-only routes** (`http.py` `Request._serve_db`): with a read-only cursor the row cannot be written; Odoo uses
  one only with a replica database or in tests (`orm/registry.py:258`). The shop's `shop` (`website_sale/controllers/
  main.py:285`) and `product` (559) routes are read/write.

## Task 4.3 — search and click events (FR6)

Module 19.0.0.7.0. Read in Odoo 19.0 (`.odoo-src/odoo/addons`) before overriding:

| Odoo (file, line) | Odoo's behaviour | What we add |
|---|---|---|
| `website_sale/controllers/main.py:285`, `WebsiteSale.shop()` | builds the products page and returns `request.render("website_sale.products", values)`: a **lazy** response, rendered after the controller returns | after `super()`, only with a search text and that template: one `search` event (query as typed, masked and capped; normalized query; `search_count` shown; pager page; category and price filters; engine and `took_ms` of our Task 3.3 `SearchOutcome`), and `lost_demand_link_params` in the page values. A redirect (deprecated `?category=`, 301) or an error page logs nothing |
| `website_sale/controllers/main.py:559`, `WebsiteSale.product()` | renders `website_sale.product`, or answers 301 when the category of the URL does not match | after `super()`, only when that template is rendered: `click` (valid `sid` + `pos`) or `product_view` |
| `website_sale/views/templates.xml:827`, template `website_sale.products` | sets `product_href = product._get_product_url(category, product_query_params, grouped_attributes_values)` per tile (`models/product_template.py:1117` builds the query string) | `views/website_templates.xml` replaces the `t-value`: a copy of the parameters with `sid` and `pos` (1-based across pages) when our function is in the values; Odoo's expression otherwise |
| `odoo/http.py:1035`, `SessionStore.rotate` | soft rotation every 3 h keeps the first 42 characters (`STORED_SESSION_BYTES`), a login or logout changes the whole identifier | `session.id` = HMAC-SHA256 of those 42 characters with `EVENT_HASH_SECRET` |
| `odoo/tests/test_cursor.py`, `TestCursor.commit` | runs pre-commit callbacks, drops post-commit ones | why HttpCase tests see outbox rows and never start the wake-up thread |

New model `lost_demand.event.outbox` (read-only for administrators) and job "Lost-demand search: send shop events
to Elasticsearch" (`data/ir_cron_data.xml`, every minute + woken). The write path uses `cr.precommit`, a savepoint
(`cr.savepoint(flush=False)`), `SET LOCAL lock_timeout`, and `cr.execute(..., log_exceptions=False)` so a failed
insert is never logged with its payload; the wake-up uses `cr.postcommit`, `Registry(db).cursor()` and
`ir.cron._trigger()` (`base/models/ir_cron.py:735`), as decided in Task 4.2.

## Task 4.4 — cart and purchase events (FR6)

Module 19.0.0.8.0. Read in Odoo 19.0 (`.odoo-src/odoo/addons`) before overriding:

| Odoo (file, line) | Odoo's behaviour | What we add |
|---|---|---|
| `website_sale/controllers/cart.py:75`, `Cart.add_to_cart()` (`/shop/cart/add`) | creates the cart if needed (`website._create_cart()`), adds the product and its linked products (optional products, combo items) with `sale.order._cart_add()` (`website_sale/models/sale_order.py:347`), which updates an existing line or lowers the quantity (stock) | cart quantity per product read before and after `super()`; each rise → `add_to_cart`, each fall → `remove_from_cart`, `cart.quantity` = size of the change; the request's session hash, traffic and run ID written on the order |
| `website_sale/controllers/cart.py:277`, `Cart.quick_add()` | calls `self.add_to_cart()` | not overridden: goes through our `add_to_cart` |
| `website_sale/controllers/cart.py:336`, `Cart.update_cart()` (`/shop/cart/update`) | sets one line's quantity (`_cart_update_line_quantity()`, `sale_order.py:455`); 0 or less deletes the line | same before/after comparison |
| `website_sale/controllers/cart.py:487`, `Cart.clear_cart()` (`/shop/cart/clear`) | deletes every line | same: one `remove_from_cart` per product |
| `website_sale/controllers/reorder.py:18`, `CustomerPortal.my_orders_reorder()` | adds a past order's lines through its own `Cart()` instance (l.39): the **base** class, so our `add_to_cart` does not run | wrapped the same way, so re-order adds are counted once |
| `sale/models/sale_order.py:1168`, `SaleOrder.action_confirm()` (via `website_sale/models/sale_order.py:249`, which assigns the salesperson of website orders) | checks, `state = 'sale'`, `_action_confirm()` (stock pickings), lock, email | after `super()` returned, for orders with `website_id`: one `purchase` event per line with a product, not `display_type`, not `is_delivery` (`delivery/models/sale_order_line.py:9`), not `is_downpayment`; `order.id` = `name`, `order.line_amount` = `price_total` rounded to the currency |
| `sale/models/payment_transaction.py:108`, `_check_amount_and_confirm_order()` | confirms the order when the paid amount is reached, from `_post_process()`: in `/payment/status/poll` or in the post-processing job | read only: why the session is stored on the order (no shopper request at confirmation time) |
| `odoo/sql_db.py:137`, `_FlushingSavepoint.rollback` → `BaseCursor.clear()` (l.189) | a rolled-back savepoint or transaction also clears the pre-commit callbacks | read only: a failed confirmation leaves no event queued; ours are queued only after `super()` returned anyway |

New fields on `sale.order` (`lost_demand_session_id`, `lost_demand_traffic`, `lost_demand_run_id`; `copy=False`,
group `base.group_system`): a module upgrade only adds three columns. New method on `sale.order.line`:
`_lost_demand_sells_product()`. `lost_demand.product.index._event_product_facts()` gives the same product facts to
click, cart and purchase events (services/events.py `product_facts`).

## Task 6.1a — search ID on add-to-cart events (FR6, for FR8)

Module version unchanged (controllers only: no model, view or data change). The unsatisfied-query signal (`04` §8.2)
needs to know whether a search was followed by a click **or an add-to-cart**; an add-to-cart request carries no
search parameter, so the click remembers it. Read in Odoo 19.0 before using:

| Odoo (file, line) | Odoo's behaviour | What we add |
|---|---|---|
| `odoo/http.py:1137`, `Session` (`__setitem__` l.1154; saved in `Request._save_session`, l.2160) | a per-visitor dictionary kept server side; every value goes through `json.loads(json.dumps(...))` and marks the session dirty; a dirty session is saved with the response | on a `click` (product page with valid `sid`/`pos`, our `WebsiteSale.product()` override from Task 4.3), the key `lost_demand_clicked_searches` gets `[template ID, search ID]` pairs, one per product, newest last, at most 20 (`services/events.py` `remember_clicked_search`) |
| `website_sale/controllers/cart.py:75`, `Cart.add_to_cart()` (already wrapped in Task 4.4) | adds the product (and linked products) to the cart | each `add_to_cart` event of this route reads the pair of its product (`clicked_search`) and sends `search.id`; `quick_add` goes through it; `update_cart`, `clear_cart` and reorder carry no search ID |
| `website_sale/controllers/main.py:808`, `WebsiteSale._prepare_product_values()` | puts the `product.template` in the page values (`'product': product`, l.864) | read only: the remembered ID is the template's, as in the events |

A malformed session value is ignored, never raised; a failure to remember only costs the next add its search ID
(the click event is already logged). Whether the add came within 120 s of the search is decided by the detection
job from the timestamps, not here.

## Task 6.1b — lost-demand detection service (FR8)

Module 19.0.0.9.0 (new settings fields and view; upgrade with `-u`). No Odoo method overridden. Used, read in Odoo 19.0:

| Odoo (file, line) | Odoo's behaviour | What we add |
|---|---|---|
| `base/models/res_config.py:221`, `ResConfigSettings` fields with `config_parameter=` (`get_values` l.264, `set_values` l.330) | Odoo reads and writes such a field as an `ir.config_parameter` itself, converting it to the field's type | eight threshold fields (`lost_demand_detect_*`, parameters `website_sale_lost_demand.detect_*`), defaults from the service's `DetectionSettings`, an `@api.constrains` that refuses values the service cannot use; a block "Lost-demand detection" in Website settings (`views/res_config_settings_views.xml`) |
| `base/models/ir_config_parameter.py:60`, `IrConfigParameter.get_param` | returns the stored string, or the default (`False`) | `lost_demand.detector` reads the thresholds with it; an unreadable value keeps its default and is logged |
| `stock/models/product.py`, `ProductProduct.free_qty` (via our `lost_demand.product.index._free_quantities`, Task 3.1) | free quantity in a warehouse | the out-of-stock rule uses the same stock figure as the product index; only `is_storable` templates can be out of stock |

New model `lost_demand.detector` (`models.AbstractModel`, no table, no access rights needed): `_detect(end=None)`
runs the service through `EsService.admin_call` (hard deadline, outside the shoppers' circuit breaker) on
`shop-events` and returns plain values. Private method: not callable over JSON-2.

## Task 6.2 — lost-demand runs, signals and scheduled job (FR8)

Module 19.0.0.10.0 (new models, views, menus, a cron and a data parameter; new dependency `purchase` for the
buyer group and the Purchase menu; upgrade with `-u`). No Odoo method overridden. Used, read in Odoo 19.0:

| Odoo (file, line) | Odoo's behaviour | What we add |
|---|---|---|
| `odoo/orm/models.py:5611`, `BaseModel.try_lock_for_update` | `SELECT ... FOR UPDATE SKIP LOCKED` on the records; returns those it could lock | the job's run lock: each run locks the row of the system parameter `website_sale_lost_demand.lost_demand_job_lock` (`data/ir_cron_data.xml`); a run that cannot lock it writes nothing ("Run now" says a run is in progress, the cron logs and skips). The lock lasts until the run's transaction ends |
| `base/models/ir_cron.py:308`, `IrCron._acquire_one_job` | locks the cron's own row (`FOR NO KEY UPDATE SKIP LOCKED`) so the scheduler never runs the same cron twice | not enough here: "Run now" does not go through the scheduler, hence the lock above |
| `base/models/ir_cron.py:150`, `IrCron.method_direct_trigger` | Odoo's "Run Manually" for a cron; needs write access on `ir.cron` | not used: "Run now" is our own button (`lost_demand.run.action_run_now`), for shop managers and administrators, that runs the same method as the cron |
| `purchase/security/purchase_security.xml:11`, `purchase.group_purchase_user`; `purchase/views/purchase_views.xml:6`, `menu_purchase_root`; `website/views/website_views.xml:399`, `website.menu_reporting` | the standard buyer group and menus | buyers read signals (Purchase › Lost demand › Signals); shop managers read signals and runs and use "Run now" (Purchase › Lost demand, Website › Reporting › Lost demand); administrators may also delete runs and signals; nobody writes them by hand |

New models: `lost_demand.run` (`running → done | failed`; window, thresholds, what was read, counts, duration,
error) and `lost_demand.signal` (one per kind + key, database constraint `unique(kind, key)`; `active → resolved`
when a run no longer detects it and its last event is before that run's window; active again if detected again).
The whole run is one transaction: no intermediate commit, so a crash leaves nothing half written.

## Task 6.3 — restock proposals and draft RFQs (FR9)

Module 19.0.0.11.0 (new model, wizard, views and menu; dependency `purchase` replaced by `purchase_stock`, so a
confirmed RFQ makes the receipt that brings the stock back; upgrade with `-u`). No Odoo method overridden. Used,
read in Odoo 19.0:

| Odoo (file, line) | Odoo's behaviour | What we add |
|---|---|---|
| `product/models/product_product.py:1067`, `ProductProduct._select_seller` (filters in `_get_filtered_sellers`, l.1038) | picks the vendor line for a quantity; with `quantity=None` the minimum-quantity filter is skipped | the proposal's vendor and the vendor minimum used by the suggested quantity |
| `purchase/models/purchase_order_line.py:690`, `PurchaseOrderLine._prepare_purchase_order_line` | the values of an RFQ line: vendor price, taxes, description, planned date | "Approve" creates the line with them on a draft RFQ of the vendor (Origin "Lost demand"; one this module made is extended, never a hand-made one); nothing is confirmed |
| `purchase/models/purchase_order.py:105`, `PurchaseOrder.state`; `purchase_order_line.py:72`, `qty_received` (stored) | the order's status; quantity received through the receipt | the proposal's `ordered` state follows the RFQ (computed, stored; no override of `purchase.order`); a proposal stays open until received or its RFQ is cancelled |

New models: `lost_demand.proposal` (`draft → approved → ordered`, `draft → dismissed`; product, vendor, add-to-cart
attempts, suggested quantity of `services/restock.py`, quantity editable while to decide, links to the signal, the
run and the RFQ line) and the wizard `lost_demand.proposal.dismiss` (reason, note). The job makes one draft per
out-of-stock signal unless the product has an open proposal or one dismissed within the run's window.

## Task 6.3b — basic "customers asked for" entries (FR10, basic)

Module 19.0.0.12.0 (new model, wizard, views and menu; no new dependency; upgrade with `-u`). No Odoo method or
view inherited. New models: `lost_demand.asked_for` (`new → handled | ignored`, `handled → new`; kind `query` or
`product`, key, counts summed over the query's zero-result and unsatisfied signals, most distinct shoppers,
trend by the detection's own rule `services/lost_demand.py` `trend`, links to the signals and runs, action taken)
and the wizard `lost_demand.asked_for.handle` (what was done, note). The job (`_run_job`) calls
`lost_demand.asked_for._upsert` after the proposals; `_propose` now returns the vendor-less product IDs. A handled
entry is reopened only by a run whose window starts after the handling (as for dismissed proposals).

## Task 9.1 — suggestions in the search bar (FR4)

Module 19.0.0.13.0. `Website.autocomplete` (`website/controllers/main.py:498`, route `/website/snippet/autocomplete`)
answers the search bar: it searches, then renders five rows. For the shop's search bar we ask Elasticsearch once, at
most 100 ms: popular searches (index `shop-suggestions`) and product names (`name.sayt`, typos allowed). `super()`
still renders the products; popular searches are ordinary rows put before them, so Odoo's JavaScript and template
are unchanged. `website._search_exact` (`website/models/website.py:2084`) receives the IDs through the request and
keeps their order; Odoo's own domain still decides what the visitor may see. Any failure: Odoo's suggestions.
A popular search is a query that found products in at least 3 sessions in the last 30 days: a rare text, perhaps
personal, is never shown to others. New model `lost_demand.suggestion` (abstract) and an hourly scheduled action.

## Task 9.2 — filters with counts (FR5)

Module 19.0.0.15.0. On a search results page, a bar gives the brands, price ranges, categories and "in stock only",
each with its number of products. `services/facets.py`: the choices go to `post_filter` and each count ignores its
own group. Price and category reuse Odoo's own parameters and address; `brand` and `in_stock` are new parameters.

| Odoo 19.0 | What Odoo does | What we add |
|---|---|---|
| `WebsiteSale._shop_get_query_url_kwargs` (`website_sale/controllers/main.py:249`) | the parameters every link of the page keeps | `brand`, `in_stock` |
| `WebsiteSale._get_search_options` (line 214) | the options of the shop's search | the brand |
| `WebsiteSale._get_additional_shop_values` (line 262) | an empty hook for the page's values | the counts and the choices |
| `product.template._search_get_detail` (`website_sale/models/product_template.py:873`) | the shop's filter domain | the brand (always); the stock when Odoo answers |
| `website_sale.products` (`website_sale/views/templates.xml:635`) | the page header | the bar after it |

When Odoo answers (outage) there are no counts, so no bar, but the chosen filters still apply.

## Task 9.3 — the full "customers asked for" list (FR10)

Module 19.0.0.14.0. No Odoo method or view is overridden. Each query entry shows up to 5 products of the full
catalog that match it, unpublished and sold-out ones included; the job looks them up for new and reopened entries
(at most 50 per run), and a button does it on demand. "Add synonym", "Create product" and "Publish" open or run
Odoo's own form or field with the buyer's own rights, and mark the entry handled only once the record is saved.

## Task 6.4a — full-loop scenario (`shop scenario full-loop`, FR8–FR9)

No override, module unchanged (19.0.0.12.0). Odoo calls the host tool makes over JSON-2 (as the integration
user), read in Odoo 19.0:

| Odoo (file, method) | Odoo's behaviour | What we do |
|---|---|---|
| `purchase/models/purchase_order.py`, `button_confirm` (l.625) | for a draft or sent RFQ: checks, adds the vendor to the product, then `button_approve` (state `purchase`), or `to approve` under double validation | `--auto` confirms the scenario's RFQ; the human mode waits for state `purchase` |
| `purchase_stock/models/purchase_order.py`, `button_approve` (l.179) / `_create_picking` (l.377) | approving a purchase order creates its receipt | the scenario reads the order's `picking_ids` |
| `stock/models/stock_picking.py`, `button_validate` (l.1438), `_pre_action_done_hook` (l.1513) | fills each move's quantity with its demand when nothing is set, marks the moves picked, then may answer a wizard (backorder, reception report) instead of `True` | `--auto` validates the receipt and stops on any answer other than `True` |
| `stock/models/stock_quant.py`, `action_apply_inventory` (l.433) | applies a counted quantity (inventory mode) | the stock-out, as `shop probe products` does |
| `odoo/cli/shell.py` | the shell rolls back at the end unless the script commits | `run_lost_demand_job.py` commits the run of `_run_job(trigger="manual")` |

## Wake-up fix (between Task 4.6 and 4.7)

No override. Calls and behaviour relied on, read in Odoo 19.0:

| Odoo (file, method) | Odoo's behaviour | What we do |
|---|---|---|
| `base/models/ir_cron.py`, `_trigger` / `_trigger_list` | `at=None` dates the trigger `fields.Datetime.now()` (seconds); notifies the cron threads after the commit when `min(at) <= now` | `_nudge` passes `at = now - 5 s`, so a clock step back cannot leave the trigger in the future |
| `base/models/ir_cron.py`, `_get_ready_sql_condition`, `_clear_schedule` | a job is ready when a trigger has `call_at <= cr.now()`; triggers with `call_at <=` the second of `cr.now()` are deleted before the job runs | read only: why a future-dated trigger is ignored, and why an early one is cleared normally |
| `service/server.py`, `ThreadedServer.cron_thread` | the cron thread waits on `LISTEN cron_trigger` or at most `SLEEP_INTERVAL` (60 s) + its number | read only: a missed signal costs up to about a minute |
