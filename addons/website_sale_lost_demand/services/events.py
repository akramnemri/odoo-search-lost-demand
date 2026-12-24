"""Shop events: build `search`, `click` and `product_view` events (Task 4.3, FR6), `add_to_cart`,
`remove_from_cart` and `purchase` events (Task 4.4). An `add_to_cart` carries the `search.id` of the search
that led the shopper to the product, when there is one (Task 6.1a): the unsatisfied-query signal (04 §8.2)
counts a search as answered when a click or an add-to-cart carries its ID.

Pure Python, no `odoo` import: the controllers (controllers/main.py, controllers/cart.py) and the order
confirmation (models/sale_order.py) gather the values and call these builders; models/event_outbox.py stores
the result. Schema: docs/ai/04_DATA_SEARCH_EVALUATION.md §7,
checked again by Elasticsearch (strict mapping, pipeline `shop-events-ingest`, ADR-009). Fields required for
one event type only are checked here, where the event is built.

Privacy (docs/ai/01_ARCHITECTURE.md §9, §12): no IP address, user agent, name, email or Odoo user ID ever
enters an event. The session is an HMAC of Odoo's session identifier with `EVENT_HASH_SECRET`; the query is
cleaned, masked (emails, phone numbers) and capped at 200 characters before it is stored.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from .product_index import ProductValues
from .shop_search import KEY_HEADER, _same_secret

HASH_SECRET = "LOST_DEMAND_EVENT_HASH_SECRET"  # pragma: allowlist secret (a variable name)
# A secret shorter than this is treated as unset: `shop env init` generates 43 characters.
HASH_SECRET_MIN_LENGTH = 16
MAX_QUERY_CHARS = 200
EMAIL_MASK = "<email>"
PHONE_MASK = "<phone>"

# Evaluation switches of an event (honoured only with the load-test key, docs/ai/02_CODING_STANDARDS.md §11).
TRAFFIC_HEADER = "X-Lost-Demand-Traffic"
RUN_HEADER = "X-Lost-Demand-Run"
HUMAN = "human"
# A request carrying the right key is never a shopper: without a traffic header it counts as `eval`, so the
# evaluation harness of Task 3.4 never adds searches to the lost-demand data.
KEYED_DEFAULT = "eval"
KEYED_TRAFFIC = ("virtual", "eval", "probe")
_RUN_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")

# Click parameters on result links: `sid` = the search's UUID, `pos` = 1-based position across pages.
MAX_POSITION = 10_000

# Cart events: the direction is the event type, `cart.quantity` the size of the change (always > 0).
ADD_TO_CART = "add_to_cart"
REMOVE_FROM_CART = "remove_from_cart"

# Searches remembered for the cart (Task 6.1a): an add-to-cart request carries no `sid`, so a click on a
# search result stores [template ID, search ID] in the shopper's Odoo session (server side), and the add of
# that product reads it back. One pair per product, the newest last; the oldest are dropped past the limit.
CLICKED_SEARCHES_KEY = "lost_demand_clicked_searches"
MAX_REMEMBERED_SEARCHES = 20

# Email: something@domain.tld. Phone: 7 to 15 digits, maybe a leading +, with spaces, dots, dashes or
# brackets between them. Long plain numbers (13-digit barcodes) are masked too: privacy before detail.
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_CANDIDATE = re.compile(r"(?<![\w+])\+?\(?\d[\d\s().-]*\d(?!\w)")
_PHONE_DIGITS = (7, 15)


# --- query: clean, mask, cap, normalize ---


def mask_query(text: str) -> str:
    """Emails become `<email>`, phone-like numbers `<phone>`."""
    masked = _EMAIL.sub(EMAIL_MASK, text)

    def phone(match: re.Match[str]) -> str:
        digits = sum(char.isdigit() for char in match.group())
        low, high = _PHONE_DIGITS
        return PHONE_MASK if low <= digits <= high else match.group()

    return _PHONE_CANDIDATE.sub(phone, masked)


def stored_query(raw: str | None) -> str:
    """The query as an event stores it: control characters removed, whitespace collapsed, masked, then capped
    (masking first: a cut must never leave half an email)."""
    cleaned = " ".join("".join(" " if unicodedata.category(c)[0] == "C" else c for c in raw or "").split())
    return mask_query(cleaned)[:MAX_QUERY_CHARS].strip()


def normalize_query(text: str) -> str:
    """docs/ai/04 §8.1. A copy of tools/shoptools/data/normalize.py (the module cannot import the tools); a
    host test checks both give the same output. Change both or neither.

    NFKC, case-fold, trim and collapse whitespace, strip punctuation (Unicode P*) and spaces at both ends.
    Symbols are not punctuation: `<email>`, `<phone>`, "c++" and "$20" keep their characters."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    collapsed = " ".join(folded.split())
    start, end = 0, len(collapsed)
    while start < end and _is_edge(collapsed[start]):
        start += 1
    while end > start and _is_edge(collapsed[end - 1]):
        end -= 1
    return collapsed[start:end]


def _is_edge(character: str) -> bool:
    return character == " " or unicodedata.category(character).startswith("P")


# --- who sent the request ---


@dataclass(frozen=True)
class Origin:
    """The event fields that describe the request rather than the page."""

    session_id: str  # 64 hex characters (HMAC-SHA256)
    traffic: str = HUMAN
    run_id: str = ""


def hash_secret(environ: Mapping[str, str]) -> str:
    """The session hashing secret, or "" when unset or too short (then no event is logged)."""
    secret = environ.get(HASH_SECRET, "").strip()
    return secret if len(secret) >= HASH_SECRET_MIN_LENGTH else ""


def hash_session(secret: str, session_key: str) -> str:
    """HMAC-SHA256 of the session identifier: stable for one session, useless without the secret."""
    return hmac.new(secret.encode("utf-8"), session_key.encode("utf-8"), hashlib.sha256).hexdigest()


def request_origin(
    headers: Mapping[str, str], load_test_key: str, secret: str, session_key: str
) -> Origin | None:
    """`None` when events are off (no secret) or the session is unknown. `traffic` and `labels.run_id` come
    from the request only with the right load-test key; otherwise the request is a shopper's (`human`)."""
    if not secret or not session_key:
        return None
    sent = (headers.get(KEY_HEADER) or "").strip()
    session_id = hash_session(secret, session_key)
    if not (load_test_key and sent and _same_secret(sent, load_test_key)):
        return Origin(session_id)
    traffic = (headers.get(TRAFFIC_HEADER) or "").strip()
    run_id = (headers.get(RUN_HEADER) or "").strip()
    return Origin(
        session_id,
        traffic=traffic if traffic in KEYED_TRAFFIC else KEYED_DEFAULT,
        run_id=run_id if _RUN_ID.fullmatch(run_id) else "",
    )


# --- click parameters ---


def parse_click(sid: Any, pos: Any) -> tuple[str, int] | None:
    """(search ID, position) when `sid` is a UUID and `pos` an integer 1-10,000; otherwise None (the page view
    is then a `product_view`). Never raises: these come straight from the URL."""
    if not isinstance(sid, str) or not isinstance(pos, str) or len(sid) > 36 or len(pos) > 5:
        return None
    try:
        search_id = str(uuid.UUID(sid))
    except ValueError:
        return None
    if search_id != sid or not pos.isascii() or not pos.isdigit():  # exactly as our links write it
        return None
    position = int(pos)
    return (search_id, position) if 1 <= position <= MAX_POSITION else None


# --- searches remembered for the cart (Task 6.1a) ---


def _search_id(value: Any) -> str | None:
    """`value` when it is a UUID written the way our links write it (lower case, with dashes), else None."""
    if not isinstance(value, str) or len(value) != 36:
        return None
    try:
        return value if str(uuid.UUID(value)) == value else None
    except ValueError:
        return None


def _remembered_pairs(remembered: Any) -> list[tuple[int, str]]:
    """The well-formed (template ID, search ID) pairs of a session value, oldest first. The value comes from
    the session file, so anything else (another shape, a bool, a malformed ID) is dropped, never raised."""
    if not isinstance(remembered, list):
        return []
    pairs = []
    for item in remembered:
        if not isinstance(item, list | tuple) or len(item) != 2:
            continue
        template_id, search_id = item
        if isinstance(template_id, int) and not isinstance(template_id, bool) and _search_id(search_id):
            pairs.append((template_id, search_id))
    return pairs


def remember_clicked_search(remembered: Any, template_id: int, search_id: str) -> list[list[Any]]:
    """The session value after a click on product `template_id` from search `search_id`: this pair becomes the
    newest, replacing an older one for the same product; at most MAX_REMEMBERED_SEARCHES pairs are kept.
    Lists, not tuples: Odoo stores session values as JSON (odoo/http.py, `Session.__setitem__`)."""
    if _search_id(search_id) is None:
        raise ValueError("a remembered search needs a search ID written as a UUID")
    kept = [[tid, sid] for tid, sid in _remembered_pairs(remembered) if tid != template_id]
    kept.append([template_id, search_id])
    return kept[-MAX_REMEMBERED_SEARCHES:]


def clicked_search(remembered: Any, template_id: int) -> str | None:
    """The search ID of the last click on product `template_id` remembered in the session, else None."""
    for tid, search_id in reversed(_remembered_pairs(remembered)):
        if tid == template_id:
            return search_id
    return None


# --- builders ---


@dataclass(frozen=True)
class SearchFilters:
    category_id: int | None = None
    price_min: float | None = None
    price_max: float | None = None
    brand: str | None = None
    in_stock_only: bool | None = None


@dataclass(frozen=True)
class ProductFacts:
    template_id: int
    ref: str | None = None  # ESCI product ID (internal reference)
    category: str | None = None  # public category name
    brand: str | None = None
    price: float | None = None
    in_stock: bool | None = None


def product_facts(values: ProductValues, category: str | None = None) -> ProductFacts:
    """What an event says about a product, from the values the product index reads (one source for both).
    `category`: the category of the page's URL when there is one, else the product's first public category.
    A product that does not track stock is never sold out in the shop."""
    first = values.categories[0][1] if values.categories else None
    return ProductFacts(
        template_id=values.template_id,
        ref=values.ref,
        category=category or first,
        brand=values.brand,
        price=values.price,
        in_stock=values.free_qty > 0 or not values.is_storable,
    )


def with_category(facts: ProductFacts, category: str | None) -> ProductFacts:
    return replace(facts, category=category) if category else facts


def new_id() -> str:
    return str(uuid.uuid4())


def timestamp(moment: datetime | None = None) -> str:
    """UTC, milliseconds, `Z`: the format of the sample events (tools/shoptools/events.py)."""
    return (moment or datetime.now(UTC)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _base(origin: Origin, event_type: str, moment: datetime | None) -> dict[str, Any]:
    event: dict[str, Any] = {
        "@timestamp": timestamp(moment),
        "event": {"id": new_id(), "type": event_type},
        "source": "shop",
        "traffic": origin.traffic,
        "session": {"id": origin.session_id},
    }
    if origin.run_id:
        event["labels"] = {"run_id": origin.run_id}
    return event


def search_event(
    origin: Origin,
    *,
    search_id: str,
    query: str,
    result_count: int,
    page: int,
    engine: str,
    took_ms: int | None = None,
    filters: SearchFilters | None = None,
    moment: datetime | None = None,
) -> dict[str, Any] | None:
    """One search page shown to a shopper; None when nothing was typed (category browsing is no search)."""
    stored = stored_query(query)
    if not stored:
        return None
    event = _base(origin, "search", moment)
    search: dict[str, Any] = {
        "id": search_id,
        "query": stored,
        "query_normalized": normalize_query(stored),
        "result_count": int(result_count),
        "engine": engine,
        "page": int(page),
    }
    if isinstance(took_ms, int) and not isinstance(took_ms, bool):
        search["took_ms"] = took_ms  # absent on fallback: Odoo has no `took`
    filters = filters or SearchFilters()
    chosen = {
        "category_id": filters.category_id,
        "price_min": filters.price_min,
        "price_max": filters.price_max,
        "brand": filters.brand,
        "in_stock_only": filters.in_stock_only,
    }
    chosen = {name: value for name, value in chosen.items() if value is not None}
    if chosen:
        search["filters"] = chosen
    event["search"] = search
    return event


def _product(facts: ProductFacts) -> dict[str, Any]:
    product: dict[str, Any] = {"id": str(facts.template_id)}
    optional = {
        "ref": facts.ref or None,
        "category": facts.category or None,
        "brand": facts.brand or None,
        "price": float(facts.price) if facts.price is not None else None,
        "in_stock": facts.in_stock,
    }
    product.update({name: value for name, value in optional.items() if value is not None})
    return product


def click_event(
    origin: Origin, *, search_id: str, position: int, product: ProductFacts, moment: datetime | None = None
) -> dict[str, Any]:
    """A product page opened from a search result link (`sid`, `pos`)."""
    event = _base(origin, "click", moment)
    event["search"] = {"id": search_id, "position": int(position)}
    event["product"] = _product(product)
    return event


def product_view_event(
    origin: Origin, *, product: ProductFacts, moment: datetime | None = None
) -> dict[str, Any]:
    """A product page opened without search context."""
    event = _base(origin, "product_view", moment)
    event["product"] = _product(product)
    return event


# --- cart and purchase ---


def cart_changes(before: Mapping[int, float], after: Mapping[int, float]) -> list[tuple[int, str, int]]:
    """(product ID, event type, quantity) for each product whose quantity in the cart changed, by product ID.

    `before` and `after` map a product (variant) ID to its quantity in the cart. A rise is an `add_to_cart`,
    a fall a `remove_from_cart`; the quantity is the size of the change, rounded to a whole unit (the shop
    sells whole units). A change that rounds to 0 is no event."""
    changes = []
    for product_id in sorted(set(before) | set(after)):
        change = round(float(after.get(product_id, 0.0)) - float(before.get(product_id, 0.0)))
        if change > 0:
            changes.append((product_id, ADD_TO_CART, change))
        elif change < 0:
            changes.append((product_id, REMOVE_FROM_CART, -change))
    return changes


def cart_event(
    origin: Origin,
    *,
    event_type: str,
    quantity: int,
    product: ProductFacts,
    search_id: str | None = None,
    moment: datetime | None = None,
) -> dict[str, Any]:
    """A product added to or removed from the cart; `quantity` is the size of the change. `search_id`: the
    search that led to the product (add_to_cart only); absent when it was not reached from a search."""
    if event_type not in (ADD_TO_CART, REMOVE_FROM_CART):
        raise ValueError(f"not a cart event type: {event_type!r}")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValueError("a cart event needs a whole quantity above 0")
    if search_id is not None and (event_type != ADD_TO_CART or _search_id(search_id) is None):
        raise ValueError("only an add_to_cart carries a search ID, written as a UUID")
    event = _base(origin, event_type, moment)
    if search_id is not None:
        event["search"] = {"id": search_id}
    event["product"] = _product(product)
    event["cart"] = {"quantity": quantity}
    return event


def purchase_event(
    origin: Origin,
    *,
    order_ref: str,
    line_amount: float,
    product: ProductFacts,
    moment: datetime | None = None,
) -> dict[str, Any]:
    """One line of a confirmed order. `order_ref` is the order reference only (no customer data);
    `line_amount` the line total, rounded to the cent."""
    if not isinstance(order_ref, str) or not order_ref.strip():
        raise ValueError("a purchase event needs the order reference")
    event = _base(origin, "purchase", moment)
    event["product"] = _product(product)
    event["order"] = {"id": order_ref.strip(), "line_amount": round(float(line_amount), 2)}
    return event
