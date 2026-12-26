"""`shop eval detection`: score the lost-demand detection on the events of one shopper run (Task 8.0c, E2).

Protocol §5.2 and §5.3. The signals come from the module's own code (services/lost_demand.py, loaded from
its file: no copy that could drift), run on the events of **this run only** (`labels.run_id`) in windows
that start with the run: [start, start + t] for t = 5, 10, ... minutes up to the run time. The last window
is the result of the run; all of them are its time-to-detection curve. Odoo's own job looks back 7 days
instead and would mix campaigns, since restoring the database does not remove events from Elasticsearch.

Definitions (protocol §5.2):
- a hidden product counts when the queries it is an Exact match of were searched at least 3 times in the
  window (page-1 searches of exactly the normalized query: a search with a typo is another text);
- reported queries = the zero-result and the unsatisfied lists together; a reported text that is no query of
  the pool (a typo) is a wrong flag, counted separately as well;
- the thresholds are the defaults of the module's code, or for `hidden-dev` (campaign D1) the grid of §5.3.

The test judgments stay closed until the freeze (Task 8.1). D1 is before it and its traffic contains test
queries: a reported test query is set aside there, neither right nor wrong, and counted. `hidden-test` and
`none` need the freeze.

Outputs: `results/<run ID>/detection.json` (git-ignored) and, for a campaign run and a scoring both on a
clean commit, `results/summary/detection-<set>-<stream>[-<variant>].md` (committed). The stock of the
products is read from the product index at the first scoring and kept in `results/<run ID>/stock.json`:
score a run before anything changes the stock (a restore, another run).
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import statistics
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import product as combinations
from pathlib import Path
from types import ModuleType
from typing import Any

from shoptools import events, shoppers_run, snapshot
from shoptools.eval import hidden
from shoptools.eval.hidden import HIDDEN_DEV, HIDDEN_TEST, NONE, DetectionEvalError

SERVICES = Path("addons") / "website_sale_lost_demand" / "services"
SERVICES_PACKAGE = "lost_demand_services"
SUMMARY_DIR = Path("results") / "summary"
SETS = (HIDDEN_DEV, HIDDEN_TEST, NONE)

# Protocol §5.3 (v1.3, D15): fixed before campaign D1.
GRID_A = (2, 3)
GRID_B = (3, 4, 5)
GRID_R = (0.5, 0.6, 0.7)
GRID_C = (5, 10, 15)
MIN_SEARCHES = 3  # a hidden product counts from this many searches (§5.2)
STEP_MINUTES = 5

HIDDEN, OUT_OF_STOCK, OTHER, UNKNOWN, SET_ASIDE = "hidden", "out_of_stock", "other", "unknown", "set_aside"


def load_services(repo_root: Path) -> tuple[ModuleType, ModuleType]:
    """The module's (lost_demand, events) services, from their files."""
    if SERVICES_PACKAGE not in sys.modules:
        folder = repo_root / SERVICES
        spec = importlib.util.spec_from_file_location(
            SERVICES_PACKAGE, folder / "__init__.py", submodule_search_locations=[str(folder)]
        )
        if spec is None or spec.loader is None:
            raise DetectionEvalError(f"cannot load {folder}")
        package = importlib.util.module_from_spec(spec)
        sys.modules[SERVICES_PACKAGE] = package
        spec.loader.exec_module(package)
    return (
        importlib.import_module(f"{SERVICES_PACKAGE}.lost_demand"),
        importlib.import_module(f"{SERVICES_PACKAGE}.events"),
    )


# --- what the queries of the pool target ---


@dataclass(frozen=True)
class Truth:
    """Normalized query (as the shop logs it) -> what it targets."""

    kinds: Mapping[str, str]  # HIDDEN, OUT_OF_STOCK, OTHER or SET_ASIDE
    hidden_queries: Mapping[str, frozenset[str]]  # hidden product -> the queries it is an Exact match of
    out_of_stock: frozenset[str]

    def kind(self, query: str) -> str:
        return self.kinds.get(query, UNKNOWN)


def build_truth(
    queries: Mapping[int, str],
    exact: Mapping[int, set[str]],
    hidden_products: set[str],
    out_of_stock: set[str],
    set_aside: Sequence[str] = (),
) -> Truth:
    """`queries`: query ID -> normalized text; `exact`: query ID -> its products of label E."""
    rank = {OTHER: 0, OUT_OF_STOCK: 1, HIDDEN: 2}
    kinds = dict.fromkeys(set_aside, SET_ASIDE)
    of_product: dict[str, set[str]] = {product: set() for product in hidden_products}
    for query_id, text in queries.items():
        products = exact.get(query_id, set())
        targeted = products & hidden_products
        kind = HIDDEN if targeted else OUT_OF_STOCK if products & out_of_stock else OTHER
        # two queries logged as one text (masked or cut): the text targets what either of them targets
        known = kinds.get(text, OTHER)
        kinds[text] = kind if known == SET_ASIDE or rank[kind] >= rank[known] else known
        for product in targeted:
            of_product[product].add(text)
    return Truth(
        kinds, {product: frozenset(texts) for product, texts in of_product.items()}, frozenset(out_of_stock)
    )


# --- the events of one window ---


@dataclass(frozen=True)
class Observed:
    """The tallies of one window, before any threshold."""

    minutes: int
    zero: Mapping[str, Any]
    unsatisfied: Mapping[str, Any]
    searches: Mapping[str, int]  # page-1 searches per normalized query, with or without results


def observe(service: ModuleType, search: Any, start: datetime, minutes: int, answer_seconds: int) -> Observed:
    window = service.Window(start, start + timedelta(minutes=minutes))
    zero = service.zero_result_tallies(search, window)
    pages = service.search_pages(search, window)
    unsatisfied = service.unsatisfied_tallies(
        pages, service.first_interactions(search, window), window, answer_seconds
    )
    searches = Counter(page.query for page in pages if page.page == 1)
    for query, tally in zero.items():
        searches[query] += int(tally.value)
    return Observed(minutes, zero, unsatisfied, searches)


def flagged_queries(service: ModuleType, observed: Observed, settings: Any) -> set[str]:
    """The reported queries: the zero-result and the unsatisfied lists together."""
    signals = [
        *service.zero_result_signals(observed.zero, {}, settings),
        *service.unsatisfied_signals(observed.unsatisfied, {}, settings),
    ]
    return {signal.key for signal in signals}


# --- the metrics of §5.2 ---


def ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def f1(precision: float | None, recall: float | None) -> float:
    if not precision or not recall:
        return 0.0
    return 2 * precision * recall / (precision + recall)


@dataclass(frozen=True)
class QueryScore:
    minutes: int
    counted: int  # hidden products searched at least 3 times
    detected: int
    counted_queries: int  # hidden queries searched at least 3 times
    recall: float | None
    reported: int  # flags judged: without the ones set aside
    right: int
    precision: float | None
    f1: float
    flags: Mapping[str, int]  # per kind of target


def searches_for(truth: Truth, product: str, observed: Observed) -> int:
    return sum(observed.searches.get(query, 0) for query in truth.hidden_queries[product])


def score_queries(truth: Truth, observed: Observed, flagged: set[str]) -> QueryScore:
    counted = [p for p in truth.hidden_queries if searches_for(truth, p, observed) >= MIN_SEARCHES]
    detected = [p for p in counted if truth.hidden_queries[p] & flagged]
    kinds = Counter(truth.kind(query) for query in flagged)
    reported = len(flagged) - kinds[SET_ASIDE]
    right = kinds[HIDDEN] + kinds[OUT_OF_STOCK]
    recall, precision = ratio(len(detected), len(counted)), ratio(right, reported)
    hidden_queries = {query for queries in truth.hidden_queries.values() for query in queries}
    return QueryScore(
        minutes=observed.minutes,
        counted=len(counted),
        detected=len(detected),
        counted_queries=sum(1 for q in hidden_queries if observed.searches.get(q, 0) >= MIN_SEARCHES),
        recall=recall,
        reported=reported,
        right=right,
        precision=precision,
        f1=f1(precision, recall),
        flags={kind: kinds[kind] for kind in (HIDDEN, OUT_OF_STOCK, OTHER, UNKNOWN, SET_ASIDE)},
    )


@dataclass(frozen=True)
class StockScore:
    c: int
    seen: int  # products of the out-of-stock set with a view, a click or an add-to-cart
    detected: int
    recall: float | None
    reported: int
    precision: float | None
    f1: float


def score_stock(
    service: ModuleType,
    demand: Mapping[str, Any],
    stock: Mapping[int, float],
    out_of_stock: frozenset[int],
    settings: Any,
) -> StockScore:
    """`out_of_stock`: the set as Odoo template IDs, like the keys of `demand` and `stock`."""
    signals = service.out_of_stock_signals(
        demand, {}, settings, lambda ids: {i: stock[i] for i in ids if i in stock}
    )
    flagged = {service.template_id(signal.key) for signal in signals}
    seen = {service.template_id(key) for key in demand} & out_of_stock
    detected = len(flagged & out_of_stock)
    recall, precision = ratio(detected, len(seen)), ratio(detected, len(flagged))
    return StockScore(
        settings.out_of_stock_min_score,
        len(seen),
        detected,
        recall,
        len(flagged),
        precision,
        f1(precision, recall),
    )


@dataclass(frozen=True)
class GridRow:
    a: int
    b: int
    r: float
    score: QueryScore


def query_grid(service: ModuleType, truth: Truth, observed: Observed) -> list[GridRow]:
    rows = []
    for a, b, r in combinations(GRID_A, GRID_B, GRID_R):
        settings = service.DetectionSettings(
            zero_result_min_searches=a, unsatisfied_min_searches=b, unsatisfied_min_rate=r
        )
        flagged = flagged_queries(service, observed, settings)
        rows.append(GridRow(a, b, r, score_queries(truth, observed, flagged)))
    return rows


def choose_queries(rows: Sequence[GridRow]) -> GridRow:
    """Best F1; ties: the higher precision, then the higher b, r and a, in that order (§5.3)."""
    return max(rows, key=lambda row: (row.score.f1, row.score.precision or 0.0, row.b, row.r, row.a))


def choose_stock(rows: Sequence[StockScore]) -> StockScore:
    """Best F1; ties: the higher c (§5.3)."""
    return max(rows, key=lambda row: (row.f1, row.c))


# --- time to detection and misses ---


@dataclass(frozen=True)
class FirstFlags:
    products: int  # hidden products reported in at least one window
    median_minutes: float | None
    median_searches: float | None


def first_flags(truth: Truth, windows: Sequence[Observed], flagged: Sequence[set[str]]) -> FirstFlags:
    """When each hidden product is first reported, and its searches up to then (to one window step)."""
    minutes, searches = [], []
    for product, queries in truth.hidden_queries.items():
        for observed, flags in zip(windows, flagged, strict=True):
            if queries & flags:
                minutes.append(observed.minutes)
                searches.append(searches_for(truth, product, observed))
                break
    if not minutes:
        return FirstFlags(0, None, None)
    return FirstFlags(len(minutes), statistics.median(minutes), statistics.median(searches))


def miss_reason(query: str, observed: Observed, settings: Any) -> str:
    """Why a hidden query searched at least once is not reported (the first threshold that fails)."""
    zero, unsatisfied = observed.zero.get(query), observed.unsatisfied.get(query)
    if zero is not None and (unsatisfied is None or zero.value >= unsatisfied.value):
        if zero.value < settings.zero_result_min_searches:
            return "below a: too few zero-result searches"
        return "one session only"
    if unsatisfied is None:
        return "every search answered or too recent"
    if unsatisfied.value < settings.unsatisfied_min_searches:
        return "below b: too few unsatisfied searches"
    if unsatisfied.details["rate"] < settings.unsatisfied_min_rate:
        return "below r: too many searches answered"
    return "one session only"


@dataclass(frozen=True)
class Miss:
    product: str
    searches: int
    counted: bool
    reason: str


def misses(truth: Truth, observed: Observed, flagged: set[str], settings: Any) -> list[Miss]:
    found = []
    for product, queries in sorted(truth.hidden_queries.items()):
        if queries & flagged:
            continue
        searches = searches_for(truth, product, observed)
        if searches < MIN_SEARCHES:
            found.append(Miss(product, searches, False, "not searched enough"))
            continue
        top = max(sorted(queries), key=lambda query: observed.searches.get(query, 0))
        found.append(Miss(product, searches, True, miss_reason(top, observed, settings)))
    return found


# --- one run ---


@dataclass(frozen=True)
class Run:
    run_id: str
    start: datetime
    minutes: int
    stream: str
    variant: str
    dirty: bool
    git: str
    ended_at: str
    searches_answered: int  # search pages the shop answered to Locust

    @property
    def steps(self) -> list[int]:
        return [*range(STEP_MINUTES, self.minutes, STEP_MINUTES), self.minutes]


def parse_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def read_run(repo_root: Path, run_id: str) -> Run:
    if Path(run_id).name != run_id or run_id in ("", ".", ".."):
        raise DetectionEvalError(f"not a run ID: {run_id!r}")
    path = repo_root / "results" / run_id / "run.json"
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
        profile = meta["config"]["profile"]
        minutes = (int(profile["run_time_s"]) + int(profile.get("warmup_s", 0))) // 60
        pages = [row for row in meta["results"] if row["name"] == shoppers_run.SEARCH_ROW]
        run = Run(
            run_id=str(meta["run_id"]),
            start=parse_time(meta["started_at"]),
            minutes=minutes,
            stream=str(meta["config"].get("traffic_stream", "")),
            variant=str(profile.get("shopper_variant", "")),
            dirty=bool(meta["git_dirty"]),
            git=str(meta["git_sha"]),
            ended_at=str(meta["ended_at"]),
            searches_answered=sum(int(row["requests"]) - int(row["failures"]) for row in pages),
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise DetectionEvalError(f"no readable shopper run at {path}: {error!r}") from error
    if minutes < 1:
        raise DetectionEvalError(f"{run_id} is shorter than one minute")
    return run


def run_filters(run: Run) -> list[dict[str, Any]]:
    return [{"term": {"labels.run_id": run.run_id}}]


def run_search(es: events.EsCall, run: Run) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    """The service's requests, limited to the events of this run."""

    def search(body: Mapping[str, Any]) -> Mapping[str, Any]:
        filters = [*body["query"]["bool"]["filter"], *run_filters(run)]
        answer = es("POST", f"/{events.STREAM}/_search", {**body, "query": {"bool": {"filter": filters}}})
        if answer.status != 200:
            raise DetectionEvalError(f"Elasticsearch refused a request: HTTP {answer.status}")
        if answer.body.get("timed_out") or answer.body.get("_shards", {}).get("failed"):
            raise DetectionEvalError("Elasticsearch gave an incomplete answer: run the command again")
        return answer.body

    return search


def logged_searches(es: events.EsCall, run: Run) -> int:
    """Every first search page of the run in the event stream, whatever its time."""
    filters = [*run_filters(run), {"term": {"event.type": "search"}}, {"term": {"search.page": 1}}]
    answer = es("POST", f"/{events.STREAM}/_count", {"query": {"bool": {"filter": filters}}})
    if answer.status != 200:
        raise DetectionEvalError(f"Elasticsearch refused a request: HTTP {answer.status}")
    return int(answer.body["count"])


def index_stock(es: events.EsCall, ids: Sequence[int]) -> dict[int, float]:
    """Free quantity of the storable products among `ids`: the values the module's job reads, which its
    index copies from Odoo (models/product_index.py `_free_quantities`)."""
    stock: dict[int, float] = {}
    for start in range(0, len(ids), 1000):
        body = {
            "size": 1000,
            "_source": ["template_id", "free_qty"],
            "query": {
                "bool": {
                    "filter": [
                        {"terms": {"template_id": list(ids[start : start + 1000])}},
                        {"term": {"is_storable": True}},
                    ]
                }
            },
        }
        answer = es("POST", f"/{hidden.PRODUCT_ALIAS}/_search", body)
        if answer.status != 200:
            raise DetectionEvalError(f"the product index does not answer: HTTP {answer.status}")
        for hit in answer.body["hits"]["hits"]:
            stock[int(hit["_source"]["template_id"])] = float(hit["_source"]["free_qty"])
    return stock


def stock_of_run(repo_root: Path, es: events.EsCall, run: Run, ids: Sequence[int]) -> dict[int, float]:
    """The stock kept from the first scoring; only products that were not asked for then are read now."""
    path = repo_root / "results" / run.run_id / "stock.json"
    asked: set[int] = set()
    stock: dict[int, float] = {}
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        asked = set(saved["asked"])
        stock = {int(key): float(value) for key, value in saved["free_qty"].items()}
    missing = sorted(set(ids) - asked)
    if missing:
        stock |= index_stock(es, missing)
        payload = {
            "read_at": hidden.utc_text(datetime.now(UTC)),
            "asked": sorted(asked | set(missing)),
            "free_qty": stock,
        }
        _write(path, json.dumps(payload) + "\n")
    return stock


# --- the slice ---


def read_truth(repo_root: Path, hidden_set: str, shop_events: ModuleType) -> tuple[Truth, dict[str, str]]:
    """The targets of the pool's queries, and the checksums of the files they come from. For `hidden-dev`,
    the test judgments are not kept: test queries are set aside."""
    names = ["queries-dev.parquet", "queries-test.parquet", "qrels.parquet", "out-of-stock.parquet"]
    if hidden_set != NONE:
        names.append(f"{hidden_set}.parquet")
    checksums = hidden.checked_files(repo_root, names)

    def texts(name: str) -> dict[int, str]:
        return {
            int(row["query_id"]): shop_events.normalize_query(shop_events.stored_query(str(row["query"])))
            for row in hidden.read_rows(repo_root, name)
        }

    dev, test = texts("queries-dev.parquet"), texts("queries-test.parquet")
    dev_only = hidden_set == HIDDEN_DEV
    exact: dict[int, set[str]] = {}
    for row in hidden.read_rows(repo_root, "qrels.parquet"):
        if row["esci_label"] == "E" and not (dev_only and row["query_set"] != "dev"):
            exact.setdefault(int(row["query_id"]), set()).add(str(row["product_id"]))
    hidden_products = (
        set()
        if hidden_set == NONE
        else {str(row["product_id"]) for row in hidden.read_rows(repo_root, f"{hidden_set}.parquet")}
    )
    out_of_stock = {str(row["product_id"]) for row in hidden.read_rows(repo_root, "out-of-stock.parquet")}
    if dev_only:
        return build_truth(dev, exact, hidden_products, out_of_stock, list(test.values())), checksums
    return build_truth({**dev, **test}, exact, hidden_products, out_of_stock), checksums


# --- the scoring of one run ---


@dataclass
class Scoring:
    run: Run
    hidden_set: str
    settings: Any
    curve: list[QueryScore]
    first: FirstFlags
    missed: list[Miss]
    stock: list[StockScore]  # one row, or the grid's three
    grid: list[GridRow] = field(default_factory=list)
    chosen_c: int = 0
    logged: int = 0

    @property
    def final(self) -> QueryScore:
        return self.curve[-1]


def score_run(
    service: ModuleType,
    es: events.EsCall,
    run: Run,
    hidden_set: str,
    truth: Truth,
    templates: Mapping[str, int],
    stock_of: Callable[[Sequence[int]], Mapping[int, float]],
) -> Scoring:
    search = run_search(es, run)
    settings = service.DetectionSettings()
    windows = [observe(service, search, run.start, t, settings.answer_seconds) for t in run.steps]
    demand = service.demand_tallies(
        search, service.Window(run.start, run.start + timedelta(minutes=run.minutes))
    )
    ids = sorted({i for i in (service.template_id(key) for key in demand) if i is not None})
    stock = stock_of(ids)
    out_of_stock = frozenset(templates[p] for p in truth.out_of_stock if p in templates)

    grid: list[GridRow] = []
    c_values = (settings.out_of_stock_min_score,)
    if hidden_set == HIDDEN_DEV:
        grid, c_values = query_grid(service, truth, windows[-1]), GRID_C
    stock_rows = [
        score_stock(service, demand, stock, out_of_stock, service.DetectionSettings(out_of_stock_min_score=c))
        for c in c_values
    ]
    chosen_c = choose_stock(stock_rows).c
    if grid:
        best = choose_queries(grid)
        settings = service.DetectionSettings(
            zero_result_min_searches=best.a,
            unsatisfied_min_searches=best.b,
            unsatisfied_min_rate=best.r,
            out_of_stock_min_score=chosen_c,
        )
    flagged = [flagged_queries(service, observed, settings) for observed in windows]
    return Scoring(
        run=run,
        hidden_set=hidden_set,
        settings=settings,
        curve=[score_queries(truth, o, f) for o, f in zip(windows, flagged, strict=True)],
        first=first_flags(truth, windows, flagged),
        missed=misses(truth, windows[-1], flagged[-1], settings),
        stock=stock_rows,
        grid=grid,
        chosen_c=chosen_c,
        logged=logged_searches(es, run),
    )


@dataclass(frozen=True)
class Excess:
    control_run: str
    minutes: int
    flags: int
    control_flags: int
    per_hour: float


def excess_flags(scoring: Scoring, control: Scoring) -> Excess:
    """Flags minus the control's, per hour, over the longest window both runs have (§5.2)."""
    ours = {score.minutes: sum(score.flags.values()) for score in scoring.curve}
    theirs = {score.minutes: sum(score.flags.values()) for score in control.curve}
    shared = ours.keys() & theirs.keys()
    if not shared:
        raise DetectionEvalError("the control run and this run have no window of the same length")
    minutes = max(shared)
    difference = ours[minutes] - theirs[minutes]
    return Excess(control.run.run_id, minutes, ours[minutes], theirs[minutes], difference / (minutes / 60))


# --- the summary ---


def _share(value: float | None) -> str:
    return "–" if value is None else f"{value:.3f}"


def _number(value: float | None) -> str:
    return "–" if value is None else f"{value:g}"


def render(scoring: Scoring, excess: Excess | None, command: str, git: str) -> str:
    run, final, s = scoring.run, scoring.final, scoring.settings
    origin = "chosen by the grid below" if scoring.grid else "the defaults of the module's code"
    lines = [
        f"# Lost-demand detection: {scoring.hidden_set}, {run.stream or 'no stream'}"
        + (f", {run.variant} shoppers" if run.variant else ""),
        "",
        f"Generated by `{command}` (git {git[:7]}). Never edited by hand.",
        "",
        f"Run `results/{run.run_id}/` (git {run.git[:7]}), {run.minutes} min of simulated shoppers. "
        f"Definitions: "
        "`docs/evaluation/protocol.md` §5.2. Stock levels and shoppers are synthetic.",
        "",
        f"Thresholds ({origin}): a = {s.zero_result_min_searches}, b = {s.unsatisfied_min_searches}, "
        f"r = {s.unsatisfied_min_rate:g}, c = {scoring.chosen_c}; {s.min_sessions} sessions, "
        f"{s.answer_seconds} s.",
        "",
        "| Measure | Value | Counts |",
        "|---|---:|---|",
        f"| Recall (hidden products) | {_share(final.recall)} | {final.detected} of {final.counted} "
        f"products searched "
        f"at least {MIN_SEARCHES} times ({final.counted_queries} hidden queries) |",
        f"| Precision (reported queries) | {_share(final.precision)} | {final.right} of {final.reported} |",
        f"| F1 | {final.f1:.3f} | |",
        f"| First report of a hidden product, median | {_number(scoring.first.median_minutes)} min | after "
        f"{_number(scoring.first.median_searches)} searches; {scoring.first.products} products; read every "
        f"{STEP_MINUTES} min |",
    ]
    if excess:
        lines.append(
            f"| Excess flags per hour | {excess.per_hour:.1f} | {excess.flags} flags, "
            f"{excess.control_flags} in the "
            f"control `{excess.control_run}`, over {excess.minutes} min |"
        )
    flags = final.flags
    lines += [
        "",
        f"Reported queries by target: {flags[HIDDEN]} hidden, {flags[OUT_OF_STOCK]} out of stock, "
        f"{flags[OTHER]} "
        f"neither, {flags[UNKNOWN]} not a query of the pool (typos)."
        + (
            f" {flags[SET_ASIDE]} test queries set aside: their judgments stay closed until the freeze."
            if scoring.hidden_set == HIDDEN_DEV
            else ""
        ),
        "",
        f"Search events of the run: {scoring.logged}; search pages answered to the shoppers: "
        f"{run.searches_answered}.",
        "",
        "## Over time",
        "",
        "| Minutes | Counted products | Recall | Reported queries | Precision |",
        "|---:|---:|---:|---:|---:|",
        *(
            f"| {c.minutes} | {c.counted} | {_share(c.recall)} | {c.reported} | {_share(c.precision)} |"
            for c in scoring.curve
        ),
        "",
        "Each row is the detection over [start, t]; products are counted within the same window.",
        "",
        "## Out-of-stock signal",
        "",
        "| c | Recall | Products of the set with demand | Precision | Reported products | F1 |",
        "|---:|---:|---:|---:|---:|---:|",
        *(
            f"| {row.c} | {_share(row.recall)} | {row.seen} | {_share(row.precision)} | {row.reported} | "
            f"{row.f1:.3f} |"
            for row in scoring.stock
        ),
    ]
    if scoring.grid:
        best = choose_queries(scoring.grid)
        lines += [
            "",
            "## Threshold grid",
            "",
            "| a | b | r | Recall | Precision | Reported queries | F1 | |",
            "|---:|---:|---:|---:|---:|---:|---:|---|",
            *(
                f"| {row.a} | {row.b} | {row.r:g} | {_share(row.score.recall)} | "
                f"{_share(row.score.precision)} | "
                f"{row.score.reported} | {row.score.f1:.3f} | {'chosen' if row is best else ''} |"
                for row in scoring.grid
            ),
            "",
            "Rule (protocol §5.3): best F1; ties: higher precision, then higher b, r, a; c: best "
            "F1, then higher c.",
        ]
    if scoring.hidden_set != NONE:
        reasons = Counter((not miss.counted, miss.reason) for miss in scoring.missed)
        lines += ["", "## Hidden products not reported", "", "| Reason | Products | Counts in the recall |"]
        lines.append("|---|---:|---|")
        lines += [
            f"| {reason} | {count} | {'no' if uncounted else 'yes'} |"
            for (uncounted, reason), count in sorted(reasons.items())
        ]
    return "\n".join(lines) + "\n"


def summary_file(scoring: Scoring) -> Path:
    parts = ["detection", scoring.hidden_set, scoring.run.stream, scoring.run.variant]
    return SUMMARY_DIR / ("-".join(part for part in parts if part) + ".md")


def _check_hidden(repo_root: Path, run: Run, expected: str) -> None:
    found = hidden.hidden_during(
        [record for _, record in hidden.records(repo_root)], hidden.utc_text(run.start), run.ended_at
    )
    if found != expected:
        raise DetectionEvalError(f"during {run.run_id} the hidden set was {found}, not {expected}")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    temporary.replace(path)


def run_detection(
    repo_root: Path,
    run_id: str,
    hidden_set: str,
    control_id: str | None = None,
    es: events.EsCall | None = None,
) -> int:
    try:
        if hidden_set not in SETS:
            raise DetectionEvalError(f"no set {hidden_set!r}: {', '.join(SETS)}")
        if hidden_set != HIDDEN_DEV:
            hidden.require_freeze(repo_root, f"scoring {hidden_set} (it reads the test judgments)")
        if control_id and hidden_set != HIDDEN_TEST:
            raise DetectionEvalError("--control goes with --set hidden-test")
        run = read_run(repo_root, run_id)
        _check_hidden(repo_root, run, hidden_set)
        service, shop_events = load_services(repo_root)
        es = es or events.es_caller("shop_tools", events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD"))
        templates = hidden.template_ids(repo_root)

        def score(one: Run, name: str) -> tuple[Scoring, dict[str, str]]:
            truth, checksums = read_truth(repo_root, name, shop_events)
            return (
                score_run(
                    service,
                    es,
                    one,
                    name,
                    truth,
                    templates,
                    lambda ids: stock_of_run(repo_root, es, one, ids),
                ),
                checksums,
            )

        scoring, checksums = score(run, hidden_set)
        excess = None
        if control_id:
            control = read_run(repo_root, control_id)
            _check_hidden(repo_root, control, NONE)
            excess = excess_flags(scoring, score(control, NONE)[0])
    except (DetectionEvalError, events.EventsError) as error:
        print(f"shop eval detection: {error}", file=sys.stderr)
        return 1

    git = snapshot.git_sha(repo_root)
    command = f"uv run shop eval detection --run {run_id} --set {hidden_set}"
    command += f" --control {control_id}" if control_id else ""
    text = render(scoring, excess, command, git)
    payload = {
        "kind": "detection",
        "command": command,
        "git": git,
        "run_id": run_id,
        "hidden_set": hidden_set,
        "data": checksums,
        "settings": asdict(scoring.settings),
        "logged_searches": scoring.logged,
        "curve": [asdict(score) for score in scoring.curve],
        "first_flags": asdict(scoring.first),
        "out_of_stock": [asdict(row) for row in scoring.stock],
        "grid": [asdict(row) for row in scoring.grid],
        "misses": [asdict(miss) for miss in scoring.missed],
        "excess": asdict(excess) if excess else None,
    }
    _write(repo_root / "results" / run_id / "detection.json", json.dumps(payload, indent=2) + "\n")
    print(text)
    if scoring.logged != run.searches_answered:
        print(
            f"shop eval detection: {scoring.logged} search events for {run.searches_answered} "
            f"answered search pages: "
            "events may still wait in Odoo's event outbox; score again when it is empty",
            file=sys.stderr,
        )
    if run.dirty or git.endswith("-dirty") or git == "unknown" or not run.stream:
        print(
            "Summary not written: a reported result needs a campaign run and a scoring on a clean commit.",
            file=sys.stderr,
        )
        return 0
    path = summary_file(scoring)
    _write(repo_root / path, text)
    print(f"Table: {path.as_posix()}")
    return 0
