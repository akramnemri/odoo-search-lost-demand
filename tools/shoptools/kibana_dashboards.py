"""The Kibana dashboards as code (Task 4.8; dashboards 1-6 of 04 §10 first built in Task 4.5).

`uv run shop kibana build` writes `kibana/dashboards.ndjson` from this file; `uv run shop kibana import`
sends it to Kibana. Seven dashboards: "0 · Overview" (headline tiles, gauges, the ordered funnel, and the key
panels of the six dashboards in collapsible sections) and dashboards 1-6, all with the same title band, the
same links bar
and the same colours. Every dashboard keeps the Task 4.5 rules: the filter
`source: shop and not traffic: (eval or probe)`, auto-refresh 5 s, its own time range, indexed fields only.

Colours (validated with the dataviz palette checker, 2026-12-11, light surface): event types use the six
reference categorical slots in their validated order; engines use four slots that pass on every pair
(a donut puts every pair side by side); the gauge bands use the reserved status colours. One colour per event
type, engine and traffic type, in every panel.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from shoptools import kibana_canvas
from shoptools import kibana_lens as k
from shoptools.kibana_lens import Panel

Json = dict[str, Any]

# Colours ----------------------------------------------------------------------------------------------------

BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET, RED = (
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
    "#ec4647",
)
EVENT_COLORS = {
    "search": BLUE,
    "add_to_cart": ORANGE,
    "click": AQUA,
    "product_view": YELLOW,
    "remove_from_cart": MAGENTA,
    "purchase": GREEN,
}
ENGINE_COLORS = {"es_tuned_stock": BLUE, "es_plain": AQUA, "odoo": YELLOW, "odoo_fallback": RED}
TRAFFIC_COLORS = {"human": BLUE, "virtual": ORANGE, "replay": AQUA}
STATUS_GOOD, STATUS_WARNING, STATUS_CRITICAL = "#0aac23", "#fbb315", "#dc3c3d"
TARGET_LINE = "#666666"

# Display targets (supervisor, 2026-12-11): shown on gauges and charts, not evaluation targets.
ZERO_RESULT_TARGET, ZERO_RESULT_TOP = 0.10, 1.0
FALLBACK_TARGET, FALLBACK_TOP = 0.01, 0.10


def lower_is_better(target: float, top: float) -> Json:
    """Green up to the target, amber up to twice the target, red above."""
    return k.bands([(0, STATUS_GOOD), (target, STATUS_WARNING), (min(2 * target, top), STATUS_CRITICAL)], top)


# Shared texts -----------------------------------------------------------------------------------------------

DEFAULT_FILTER = {
    "bool": {
        "filter": [{"term": {"source": "shop"}}],
        "must_not": [{"terms": {"traffic": ["eval", "probe"]}}],
    }
}
DEFAULT_FILTER_LABEL = "source: shop and not traffic: (eval or probe)"
SYNTHETIC = "Categories, prices and stock levels are **synthetic** (added to Amazon ESCI products)."
PRODUCT_EVENTS = "event.type : (product_view or click or add_to_cart or purchase or remove_from_cart)"
SEARCH = k.SEARCH


@dataclass
class Section:
    title: str
    rows: list[list[Panel]]
    collapsed: bool = False


@dataclass
class Dashboard:
    dashboard_id: str
    title: str
    description: str
    time_from: str
    rows: list[list[Panel]]
    sections: list[Section] = field(default_factory=list)


def _place(
    rows: Sequence[Sequence[Panel]], section_id: str | None = None
) -> tuple[list[Json], list[Json], int]:
    """Lay rows out left to right, top to bottom; returns stored panels, their references and the height."""
    stored, references, y = [], [], 0
    for row in rows:
        x = 0
        for panel in row:
            grid = {"x": x, "y": y, "w": panel.width, "h": panel.height, "i": panel.panel_id}
            if section_id:
                grid["sectionId"] = section_id
            stored.append({**panel.stored, "gridData": grid})
            references.extend(panel.references)
            x += panel.width
        if x > 48:
            raise ValueError(f"row wider than the 48-column grid: {[p.panel_id for p in row]}")
        y += max(panel.height for panel in row)
    return stored, references, y


def saved_dashboard(board: Dashboard) -> Json:
    panels, references, height = _place(board.rows)
    sections = []
    for index, section in enumerate(board.sections):
        section_id = f"s{index + 1}"
        section_panels, section_refs, _ = _place(section.rows, section_id)
        panels.extend(section_panels)
        references.extend(section_refs)
        sections.append(
            {
                "title": section.title,
                "collapsed": section.collapsed,
                "gridData": {"i": section_id, "y": height + index},
            }
        )
    ids = [panel["panelIndex"] for panel in panels]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{board.dashboard_id}: panel ids repeat")
    search_source = {
        "query": {"query": "", "language": "kuery"},
        "filter": [
            {
                "meta": {
                    "alias": DEFAULT_FILTER_LABEL,
                    "type": "custom",
                    "key": "query",
                    "value": json.dumps(DEFAULT_FILTER),
                    "disabled": False,
                    "negate": False,
                    "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.filter[0].meta.index",
                },
                "query": DEFAULT_FILTER,
                "$state": {"store": "appState"},
            }
        ],
    }
    references.append(
        {
            "id": k.DATA_VIEW_ID,
            "name": "kibanaSavedObjectMeta.searchSourceJSON.filter[0].meta.index",
            "type": "index-pattern",
        }
    )
    attributes: Json = {
        "title": board.title,
        "description": board.description,
        "panelsJSON": json.dumps(panels, separators=(",", ":")),
        "optionsJSON": json.dumps(
            {
                "useMargins": True,
                "syncColors": True,
                "syncCursor": True,
                "syncTooltips": True,
                "hidePanelTitles": False,
            }
        ),
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(search_source, separators=(",", ":"))},
        "refreshInterval": {"pause": False, "value": 5000},
        "timeRestore": True,
        "timeFrom": board.time_from,
        "timeTo": "now",
    }
    if sections:
        attributes["sections"] = sections
    return {
        "type": "dashboard",
        "id": board.dashboard_id,
        "attributes": attributes,
        "references": references,
        "managed": False,
        "coreMigrationVersion": "8.8.0",
        "typeMigrationVersion": "10.3.0",
    }


# Header: title band and links bar ---------------------------------------------------------------------------

OVERVIEW_ID = "shop-dashboard-0-overview"
BOARD_IDS = {
    0: (OVERVIEW_ID, "0 · Overview"),
    1: ("shop-dashboard-1-live-activity", "1 · Live activity"),
    2: ("shop-dashboard-2-purchase-funnel", "2 · Purchase funnel"),
    3: ("shop-dashboard-3-top-searches", "3 · Top searches"),
    4: ("shop-dashboard-4-zero-result-searches", "4 · Zero-result searches"),
    5: ("shop-dashboard-5-demand-by-category", "5 · Demand by category"),
    6: ("shop-dashboard-6-search-performance", "6 · Search performance"),
}
WORKPAD_ID = kibana_canvas.WORKPAD_ID


def header(number: int, what: str, notes: str = "") -> list[list[Panel]]:
    """Title band (what the dashboard shows, the filter, notes) and the links bar to the other dashboards."""
    _, title = BOARD_IDS[number]
    lines = [
        f"## {title}",
        what,
        "",
        f"Shop traffic only: filter `{DEFAULT_FILTER_LABEL}` · auto-refresh 5 s · "
        "links keep the time range and filters.",
    ]
    if notes:
        lines += ["", notes]
    band = k.markdown("band", "\n".join(lines), height=8 if notes else 7)
    bar = k.links("nav", [(label, board_id) for n, (board_id, label) in BOARD_IDS.items() if n != number])
    return [[band], [bar]]


# Panels shared by the overview and dashboards 1-6 -----------------------------------------------------------


def events_over_time(panel_id: str, interval: str, x_title: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    return k.lens(
        panel_id,
        f"Events per {x_title.lower()} by type (count)",
        "lnsXY",
        k.xy(
            layer,
            ["n"],
            "t",
            "bar_stacked",
            split="ty",
            colors=EVENT_COLORS,
            y_title="Events (count)",
            x_title=x_title,
        ),
        {
            layer: {
                "ty": k.terms("Event type", "event.type", "n", 10),
                "t": k.date_histogram(interval),
                "n": k.count("Events"),
            }
        },
        width=width,
        height=height,
    )


def active_sessions(panel_id: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    visualization = {
        "layerId": layer,
        "layerType": "data",
        "metricAccessor": "s",
        "color": BLUE,
        "icon": "heart",
        "iconAlign": "right",
        "subtitle": "unique session IDs, last 5 min",
    }
    return k.lens(
        panel_id,
        "Active sessions (unique session IDs, last 5 min)",
        "lnsMetric",
        visualization,
        {layer: {"s": k.unique_sessions("Active sessions", last="5m")}},
        width=width,
        height=height,
    )


def searches_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Searches (count, with trend)",
        {"n": k.count("Searches")},
        "n",
        query=SEARCH,
        color=BLUE,
        icon="compute",
        subtitle="shop searches in the time range",
        width=width,
    )


def zero_result_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Zero-result share (% of searches, with trend)",
        k.zero_result_share("z"),
        "z",
        query=SEARCH,
        color=YELLOW,
        icon="alert",
        subtitle=f"no result shown · target ≤ {ZERO_RESULT_TARGET:.0%}",
        palette=lower_is_better(ZERO_RESULT_TARGET, ZERO_RESULT_TOP),
        width=width,
    )


def fallback_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Fallback rate (% of searches, with trend)",
        k.fallback_rate("f"),
        "f",
        query=SEARCH,
        color=RED,
        icon="bolt",
        subtitle=f"answered by the Odoo fallback · target ≤ {FALLBACK_TARGET:.0%}",
        palette=lower_is_better(FALLBACK_TARGET, FALLBACK_TOP),
        width=width,
    )


def conversion_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Search → purchase (% of searching sessions, with trend)",
        k.session_conversion("c", "Search → purchase", "purchase", "search"),
        "c",
        color=GREEN,
        icon="flag",
        subtitle="sessions that searched and bought (order not checked)",
        width=width,
    )


def zero_result_gauge(panel_id: str, *, width: int, height: int) -> Panel:
    return k.gauge(
        panel_id,
        f"Zero-result share against the {ZERO_RESULT_TARGET:.0%} target (% of searches)",
        k.zero_result_share("z"),
        "z",
        goal=ZERO_RESULT_TARGET,
        top=ZERO_RESULT_TOP,
        palette=lower_is_better(ZERO_RESULT_TARGET, ZERO_RESULT_TOP),
        query=SEARCH,
        width=width,
        height=height,
    )


def fallback_gauge(panel_id: str, *, width: int, height: int) -> Panel:
    return k.gauge(
        panel_id,
        f"Fallback rate against the {FALLBACK_TARGET:.0%} target (% of searches)",
        k.fallback_rate("f"),
        "f",
        goal=FALLBACK_TARGET,
        top=FALLBACK_TOP,
        palette=lower_is_better(FALLBACK_TARGET, FALLBACK_TOP),
        query=SEARCH,
        width=width,
        height=height,
    )


def conversion_table(panel_id: str, *, width: int, height: int) -> Panel:
    columns: dict[str, k.Column] = {
        "tr": k.terms("Traffic", "traffic", "s", 5),
        "s": k.unique_sessions("Sessions"),
    }
    columns |= k.session_conversion("c1", "Search → click (%)", "click", "search")
    columns |= k.session_conversion("c2", "Click → add to cart (%)", "add_to_cart", "click")
    columns |= k.session_conversion("c3", "Add to cart → purchase (%)", "purchase", "add_to_cart")
    columns |= k.session_conversion("c4", "Search → purchase (%)", "purchase", "search")
    return k.datatable(
        panel_id,
        "Step conversion rates by traffic type (% of sessions, order not checked)",
        columns,
        ["tr", "s", "c1", "c2", "c3", "c4"],
        width=width,
        height=height,
    )


def top_queries(panel_id: str, size: int, *, width: int, height: int) -> Panel:
    return k.datatable(
        panel_id,
        "Top normalized queries (searches, distinct sessions, average results shown)",
        {
            "q": k.terms("Normalized query", "search.query_normalized", "n", size),
            "n": k.count("Searches"),
            "s": k.unique_sessions("Sessions"),
            "r": k.average("Average results shown", "search.result_count"),
        },
        ["q", "n", "s", "r"],
        query=SEARCH,
        width=width,
        height=height,
        bars={"n": BLUE},
    )


def zero_result_queries(panel_id: str, size: int, *, width: int, height: int) -> Panel:
    return k.datatable(
        panel_id,
        "Top zero-result queries (searches, distinct sessions)",
        {
            "q": k.terms("Normalized query", "search.query_normalized", "n", size),
            "n": k.count("Zero-result searches"),
            "s": k.unique_sessions("Sessions"),
        },
        ["q", "n", "s"],
        query=f"{SEARCH} and search.result_count : 0",
        width=width,
        height=height,
        bars={"n": YELLOW},
    )


def top_categories(panel_id: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    return k.lens(
        panel_id,
        "Top categories by add-to-cart and purchase (count of events; categories are synthetic)",
        "lnsXY",
        k.xy(
            layer,
            ["a", "pu"],
            "c",
            "bar_horizontal",
            series_colors={"a": EVENT_COLORS["add_to_cart"], "pu": EVENT_COLORS["purchase"]},
            y_title="Events (count)",
            x_title="Category (synthetic)",
        ),
        {
            layer: {
                "c": k.terms("Category (synthetic)", "product.category", "a", 10),
                "a": k.count("Add to cart", where='event.type : "add_to_cart"'),
                "pu": k.count("Purchase lines", where='event.type : "purchase"'),
            }
        },
        query="event.type : (add_to_cart or purchase)",
        width=width,
        height=height,
    )


def out_of_stock_demand(panel_id: str, *, width: int, height: int) -> Panel:
    return k.datatable(
        panel_id,
        "Demand on out-of-stock products (events while out of stock, count)",
        {
            "r": k.terms("Product (ESCI ID)", "product.ref", "n", 20),
            "c": k.terms("Category (synthetic)", "product.category", "n", 1),
            "n": k.count("Events"),
            "v": k.count("Views", where='event.type : "product_view"'),
            "kl": k.count("Clicks", where='event.type : "click"'),
            "s": k.unique_sessions("Sessions"),
        },
        ["r", "c", "n", "v", "kl", "s"],
        query=f"({PRODUCT_EVENTS}) and product.in_stock : false",
        width=width,
        height=height,
        bars={"n": RED},
    )


def took_percentiles(panel_id: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    return k.lens(
        panel_id,
        "Elasticsearch query time p50 / p95 (ms, Elasticsearch took)",
        "lnsXY",
        k.xy(
            layer,
            ["p50", "p95"],
            "t",
            "line",
            series_colors={"p50": BLUE, "p95": VIOLET},
            y_title="took (ms)",
            x_title="Time",
        ),
        {
            layer: {
                "t": k.date_histogram(empty_rows=False),
                "p50": k.percentile("p50", "search.took_ms", 50),
                "p95": k.percentile("p95", "search.took_ms", 95),
            }
        },
        query=SEARCH,
        width=width,
        height=height,
    )


def engine_donut(panel_id: str, *, width: int, height: int) -> Panel:
    return k.donut(
        panel_id,
        "Searches by engine (% of searches; odoo_fallback = Elasticsearch did not answer)",
        {"e": k.terms("Engine", "search.engine", "n", 10), "n": k.count("Searches")},
        "e",
        "n",
        colors=ENGINE_COLORS,
        query=SEARCH,
        width=width,
        height=height,
    )


def rate_over_time(
    panel_id: str,
    title: str,
    columns: dict[str, k.Column],
    metric: str,
    color: str,
    target: float,
    y_title: str,
    *,
    width: int,
    height: int,
) -> Panel:
    """A rate per interval with its display target as a dashed line (intervals without searches skipped)."""
    layer, target_layer = f"{panel_id}-layer", f"{panel_id}-target"
    target_column = k.static(f"Target {target:.0%}", target)
    target_column["params"]["format"] = k.PERCENT
    return k.lens(
        panel_id,
        title,
        "lnsXY",
        k.xy(
            layer,
            [metric],
            "t",
            "line",
            series_colors={metric: color},
            target=(target_layer, TARGET_LINE),
            y_title=y_title,
            x_title="Time",
        ),
        {
            layer: {"t": k.date_histogram(empty_rows=False), **columns},
            target_layer: {"target": target_column},
        },
        query=SEARCH,
        order={layer: ["t", metric, *[c for c in columns if c != metric]]},
        width=width,
        height=height,
    )


# The ordered funnel (Vega) ----------------------------------------------------------------------------------

FUNNEL_STEPS = ["search", "click", "add_to_cart", "purchase"]
FUNNEL_LABELS = ["1 · Search", "2 · Click a result", "3 · Add to cart", "4 · Purchase"]

# Painless for a scripted_metric aggregation (free on the Basic license). map: keep (session, traffic, time,
# step) of each funnel event; reduce: per session, sort by time (ties: earlier step first) and walk the
# steps in
# order: a step counts only after the previous one. A session at step k counts at steps 1..k.
FUNNEL_INIT = "state.e = new ArrayList();"
FUNNEL_MAP = (
    "String t = doc['event.type'].value; "
    "int k = t == 'search' ? 0 : t == 'click' ? 1 : t == 'add_to_cart' ? 2 : t == 'purchase' ? 3 : -1; "
    "if (k >= 0 && doc['session.id'].size() > 0) { "
    "state.e.add([doc['session.id'].value, doc['traffic'].value, "
    "doc['@timestamp'].value.toInstant().toEpochMilli(), k]); }"
)
FUNNEL_COMBINE = "return state.e;"
FUNNEL_REDUCE = (
    "Map bySession = new HashMap(); "
    "for (def part : states) { if (part == null) { continue; } "
    "for (def e : part) { bySession.computeIfAbsent(e[0], x -> new ArrayList()).add(e); } } "
    "Map reached = new HashMap(); "
    "for (def events : bySession.values()) { "
    "events.sort((a, b) -> a[2] != b[2] ? Long.compare(a[2], b[2]) : Integer.compare(a[3], b[3])); "
    "int step = 0; "
    "for (def e : events) { if (step < 4 && e[3] == step) { step++; } } "
    "def counts = reached.computeIfAbsent(events[0][1], x -> [0, 0, 0, 0]); "
    "for (int i = 0; i < step; i++) { counts[i] = counts[i] + 1; } } "
    "List rows = new ArrayList(); "
    "for (def traffic : reached.keySet()) { for (int i = 0; i < 4; i++) { "
    "rows.add(['traffic': traffic, 'step': i, 'sessions': reached[traffic][i]]); } } "
    "return rows;"
)


def funnel_query() -> Json:
    """The Elasticsearch request of the Vega funnel: the dashboard's filters, query and time range (Kibana
    fills the %…% clauses), the four funnel event types, and the scripted_metric above."""
    return {
        "index": "shop-events",
        "body": {
            "size": 0,
            "query": {
                "bool": {
                    "must": ["%dashboard_context-must_clause%"],
                    "must_not": ["%dashboard_context-must_not_clause%"],
                    "filter": [
                        "%dashboard_context-filter_clause%",
                        {"range": {"@timestamp": {"%timefilter%": True}}},
                        {"terms": {"event.type": FUNNEL_STEPS}},
                    ],
                }
            },
            "aggs": funnel_aggregation(),
        },
    }


def funnel_aggregation() -> Json:
    """The ordered-funnel aggregation alone (tested on a throwaway stream in test_kibana_es.py)."""
    return {
        "funnel": {
            "scripted_metric": {
                "init_script": FUNNEL_INIT,
                "map_script": FUNNEL_MAP,
                "combine_script": FUNNEL_COMBINE,
                "reduce_script": FUNNEL_REDUCE,
            }
        }
    }


def funnel_spec() -> str:
    """Vega-Lite: one centred bar per step (a funnel). The numbers sit in the y-axis label, two lines per step
    (step name; sessions, % of searching sessions, % of the step before): Kibana themes Vega axes for light
    and dark mode, not text marks. Traffic types are added up (the Lens table beside it splits them)."""
    names = "[" + ", ".join(f"'{text}'" for text in FUNNEL_LABELS) + "][datum.step]"
    spec = {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "data": {"url": funnel_query(), "format": {"property": "aggregations.funnel.value"}},
        "transform": [
            {"aggregate": [{"op": "sum", "field": "sessions", "as": "n"}], "groupby": ["step"]},
            {"joinaggregate": [{"op": "max", "field": "n", "as": "first"}]},
            {"window": [{"op": "lag", "field": "n", "as": "previous"}], "sort": [{"field": "step"}]},
            {"calculate": names, "as": "name"},
            {"calculate": "-datum.n / 2", "as": "left"},
            {"calculate": "datum.n / 2", "as": "right"},
            {"calculate": "datum.first > 0 ? datum.n / datum.first : 0", "as": "of_first"},
            {
                "calculate": "datum.step == 0 ? 1 : (datum.previous > 0 ? datum.n / datum.previous : 0)",
                "as": "of_previous",
            },
            {
                "calculate": (
                    "datum.name + '|' + format(datum.n, ',') + ' sessions · '"
                    " + format(datum.of_first, '.0%')"
                    " + (datum.step > 0 ? ' · ' + format(datum.of_previous, '.0%')"
                    " + ' of step ' + datum.step : '')"
                ),
                "as": "label",
            },
        ],
        "mark": {"type": "bar", "cornerRadius": 4, "height": {"band": 0.72}},
        "encoding": {
            "y": {
                "field": "label",
                "type": "nominal",
                "sort": {"field": "step"},
                "title": None,
                "axis": {
                    "labelExpr": "split(datum.value, '|')",
                    "labelFontSize": 13,
                    "labelLineHeight": 18,
                    "labelLimit": 320,
                    "labelPadding": 10,
                    "ticks": False,
                    "domain": False,
                },
            },
            "x": {"field": "left", "type": "quantitative", "axis": None},
            "x2": {"field": "right"},
            "color": {
                "field": "step",
                "type": "ordinal",
                "scale": {"domain": [0, 1, 2, 3], "range": [EVENT_COLORS[step] for step in FUNNEL_STEPS]},
                "legend": None,
            },
            "tooltip": [
                {"field": "name", "title": "Step"},
                {"field": "n", "title": "Sessions", "format": ","},
                {"field": "of_first", "title": "Of searching sessions", "format": ".1%"},
                {"field": "of_previous", "title": "Of the step before", "format": ".1%"},
            ],
        },
        "config": {"view": {"stroke": None}},
    }
    return json.dumps(spec, indent=2, ensure_ascii=False)


def vega_funnel(panel_id: str, *, width: int, height: int) -> Panel:
    return k.vega(
        panel_id,
        "Ordered purchase funnel (unique sessions; step k counts only after step k-1)",
        funnel_spec(),
        width=width,
        height=height,
    )


# Dashboards -------------------------------------------------------------------------------------------------


def overview() -> Dashboard:
    tiles = [searches_tile("t1"), zero_result_tile("t2"), fallback_tile("t3"), conversion_tile("t4")]
    wall = f"[Wall screen (Canvas)](/app/canvas#/workpad/{WORKPAD_ID})"
    return Dashboard(
        OVERVIEW_ID,
        BOARD_IDS[0][1],
        "Task 4.8: one page with the key panels of dashboards 1-6, in collapsible sections. "
        "Display targets: zero-result share ≤ 10 %, fallback rate ≤ 1 % (not evaluation targets).",
        "now-7d",
        [
            *header(
                0,
                "Every shop search, click, add-to-cart and purchase, live from Elasticsearch: "
                "headline numbers, then "
                "one section per theme. Open a numbered dashboard for the full view.",
                "Gauges: green = at or under the target, amber = up to twice it, red = above. "
                f"{wall} · {SYNTHETIC}",
            ),
            tiles,
        ],
        [
            Section(
                "Activity",
                [
                    [
                        events_over_time("a1", "auto", "Interval", width=34, height=12),
                        active_sessions("a2", width=14, height=12),
                    ]
                ],
            ),
            Section(
                "Purchase funnel",
                [[vega_funnel("f1", width=26, height=14), conversion_table("f2", width=22, height=14)]],
            ),
            Section(
                "Searches and zero results",
                [
                    [
                        top_queries("q1", 10, width=19, height=14),
                        zero_result_queries("q2", 10, width=17, height=14),
                        zero_result_gauge("q3", width=12, height=14),
                    ]
                ],
            ),
            Section(
                "Demand by category (synthetic categories)",
                [[top_categories("d1", width=24, height=14), out_of_stock_demand("d2", width=24, height=14)]],
            ),
            Section(
                "Search performance",
                [
                    [
                        took_percentiles("p1", width=22, height=12),
                        engine_donut("p2", width=14, height=12),
                        fallback_gauge("p3", width=12, height=12),
                    ]
                ],
            ),
        ],
    )


def live_activity() -> Dashboard:
    return Dashboard(
        BOARD_IDS[1][0],
        BOARD_IDS[1][1],
        "FR7 dashboard 1 (04 §10). Shop traffic, eval and probe events excluded. Auto-refresh 5 s.",
        "now-15m",
        [
            *header(
                1,
                "What shoppers do right now: events per minute by type, sessions active in the last 5 minutes"
                ", the latest searches.",
            ),
            [
                events_over_time("p1", "1m", "Minute", width=34, height=15),
                active_sessions("p2", width=14, height=15),
            ],
            [k.saved_search("p3", "shop-latest-searches")],
        ],
    )


def purchase_funnel() -> Dashboard:
    layer = "p1-layer"
    steps = [
        (label.split(" · ")[0] + " " + step.replace("_", " "), f'event.type : "{step}"')
        for label, step in zip(FUNNEL_LABELS, FUNNEL_STEPS, strict=True)
    ]
    unordered = k.lens(
        "p1",
        "Sessions reaching each step by traffic type "
        "(unique sessions; step done in the time range, order not checked)",
        "lnsXY",
        k.xy(
            layer,
            ["s"],
            "st",
            "bar_stacked",
            split="tr",
            colors=TRAFFIC_COLORS,
            y_title="Sessions (unique)",
            x_title="Funnel step",
        ),
        {
            layer: {
                "st": k.filters("Step", steps),
                "tr": k.terms("Traffic", "traffic", "s", 5),
                "s": k.unique_sessions("Sessions"),
            }
        },
        order={layer: ["st", "tr", "s"]},
        width=22,
        height=16,
    )
    return Dashboard(
        BOARD_IDS[2][0],
        BOARD_IDS[2][1],
        "FR7 dashboard 2. The Vega funnel counts a step only after the step before it in the same session; "
        "the Lens chart and table count a session at a step if it did that step in the time range "
        "(order not checked).",
        "now-7d",
        [
            *header(
                2,
                "How many sessions go from a search to a click, a cart and a purchase.",
                "Left: the **ordered** funnel (Vega; a step counts only after the step before it). "
                "Right: unordered counts by traffic type (Lens). The two differ when a session clicks "
                "or buys without searching first.",
            ),
            [vega_funnel("v1", width=26, height=16), unordered],
            [conversion_table("p2", width=48, height=10)],
        ],
    )


def top_searches() -> Dashboard:
    distinct = k.metric_tile(
        "t2",
        "Distinct normalized queries (unique count, with trend)",
        {"u": {**k.unique_sessions("Distinct queries"), "sourceField": "search.query_normalized"}},
        "u",
        query=SEARCH,
        color=AQUA,
        icon="tag",
        subtitle="after normalization (04 §8.1)",
        width=16,
    )
    average = k.metric_tile(
        "t3",
        "Results shown per search (average, with trend)",
        {"r": k.average("Average results shown", "search.result_count")},
        "r",
        query=SEARCH,
        color=VIOLET,
        icon="sortUp",
        subtitle="after Odoo re-filtering",
        width=16,
    )
    return Dashboard(
        BOARD_IDS[3][0],
        BOARD_IDS[3][1],
        "FR7 dashboard 3. Normalized queries (04 §8.1).",
        "now-7d",
        [
            *header(
                3,
                "What shoppers search for: the most frequent normalized queries, "
                "with sessions and results shown.",
            ),
            [searches_tile("t1", width=16), distinct, average],
            [top_queries("p1", 25, width=48, height=20)],
        ],
    )


def zero_result_searches() -> Dashboard:
    count_tile = k.metric_tile(
        "t2",
        "Zero-result searches (count, with trend)",
        {"n": k.count("Zero-result searches")},
        "n",
        query=f"{SEARCH} and search.result_count : 0",
        color=YELLOW,
        icon="alert",
        subtitle="searches with no result shown",
        width=16,
        height=9,
    )
    share = k.zero_result_share("z")
    count_layer = "p3-layer"
    zero_count = k.lens(
        "p3",
        "Zero-result searches over time (count)",
        "lnsXY",
        k.xy(
            count_layer,
            ["n"],
            "t",
            "bar",
            series_colors={"n": YELLOW},
            y_title="Searches (count)",
            x_title="Time",
            legend=False,
        ),
        {count_layer: {"t": k.date_histogram(), "n": k.count("Zero-result searches")}},
        query=f"{SEARCH} and search.result_count : 0",
        width=24,
        height=12,
    )
    tile = zero_result_tile("p4", width=16)
    tile.height = 9
    return Dashboard(
        BOARD_IDS[4][0],
        BOARD_IDS[4][1],
        "FR7 dashboard 4. Zero results = no result shown to the shopper. "
        "Display target 10 % (not an evaluation target).",
        "now-7d",
        [
            *header(
                4,
                "Searches that showed nothing: the first sign of lost demand (04 §8).",
                "Display target: zero-result share ≤ 10 % (dashed line).",
            ),
            [tile, zero_result_gauge("g1", width=16, height=9), count_tile],
            [
                rate_over_time(
                    "p2",
                    "Zero-result share over time (% of searches)",
                    share,
                    "z",
                    YELLOW,
                    ZERO_RESULT_TARGET,
                    "Zero-result share (%)",
                    width=24,
                    height=12,
                ),
                zero_count,
            ],
            [zero_result_queries("p1", 25, width=48, height=14)],
        ],
    )


def demand_by_category() -> Dashboard:
    layer = "p1-layer"
    over_time = k.lens(
        "p1",
        "Product events by category over time (count; categories are synthetic)",
        "lnsXY",
        k.xy(layer, ["n"], "t", "bar_stacked", split="c", y_title="Events (count)", x_title="Time"),
        {
            layer: {
                "c": k.terms("Category (synthetic)", "product.category", "n", 10, other=True),
                "t": k.date_histogram(),
                "n": k.count("Events"),
            }
        },
        query=PRODUCT_EVENTS,
        width=48,
        height=14,
    )
    return Dashboard(
        BOARD_IDS[5][0],
        BOARD_IDS[5][1],
        "FR7 dashboard 5. Categories and stock levels are SYNTHETIC (added to ESCI products).",
        "now-7d",
        [
            *header(
                5,
                "Where demand goes: product events by category, the categories people add to cart and buy, "
                "and demand on products that are out of stock.",
                SYNTHETIC,
            ),
            [over_time],
            [top_categories("p2", width=24, height=16), out_of_stock_demand("p3", width=24, height=16)],
        ],
    )


def search_performance() -> Dashboard:
    p95 = k.metric_tile(
        "t1",
        "Elasticsearch query time p95 (ms, with trend)",
        {
            "p": {
                **k.percentile("p95", "search.took_ms", 95),
                "params": {
                    "percentile": 95,
                    "format": {"id": "number", "params": {"decimals": 0, "suffix": " ms"}},
                },
            }
        },
        "p",
        query=SEARCH,
        color=VIOLET,
        icon="bolt",
        subtitle="Elasticsearch took; absent on fallback",
        width=16,
        height=9,
    )
    tile = fallback_tile("p4", width=16)
    tile.height = 9
    return Dashboard(
        BOARD_IDS[6][0],
        BOARD_IDS[6][1],
        "FR7 dashboard 6. took_ms is Elasticsearch's took (absent on fallback). "
        "Display target: fallback rate 1 % "
        "(not an evaluation target).",
        "now-7d",
        [
            *header(
                6,
                "How fast Elasticsearch answers, and how often the shop falls back to Odoo's own search.",
                "Display target: fallback rate ≤ 1 % (dashed line).",
            ),
            [p95, tile, fallback_gauge("g1", width=16, height=9)],
            [took_percentiles("p1", width=32, height=14), engine_donut("p2", width=16, height=14)],
            [
                rate_over_time(
                    "p3",
                    "Fallback rate over time (% of searches answered by the Odoo fallback)",
                    k.fallback_rate("f"),
                    "f",
                    RED,
                    FALLBACK_TARGET,
                    "Fallback rate (%)",
                    width=48,
                    height=12,
                )
            ],
        ],
    )


LATEST_SEARCHES = {
    "type": "search",
    "id": "shop-latest-searches",
    "attributes": {
        "title": "Latest searches (query, results shown, engine)",
        "description": "Shop search events, newest first. Queries are masked and capped at capture.",
        "tabs": [
            {
                "id": "74f46af2-164c-4ab1-8f9b-bc5d76bff559",
                "label": "Untitled",
                "attributes": {
                    "columns": ["search.query", "search.result_count", "search.engine", "search.took_ms"],
                    "grid": {},
                    "hideChart": True,
                    "isTextBasedQuery": False,
                    "sort": [["@timestamp", "desc"]],
                    "kibanaSavedObjectMeta": {
                        "searchSourceJSON": json.dumps(
                            {
                                "query": k.kql(SEARCH),
                                "filter": [],
                                "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index",
                            },
                            separators=(",", ":"),
                        )
                    },
                },
            }
        ],
    },
    "references": [
        {
            "id": k.DATA_VIEW_ID,
            "name": "kibanaSavedObjectMeta.searchSourceJSON.index",
            "type": "index-pattern",
        }
    ],
    "managed": False,
    "coreMigrationVersion": "8.8.0",
    "typeMigrationVersion": "10.13.0",
}

DASHBOARDS = (
    overview,
    live_activity,
    purchase_funnel,
    top_searches,
    zero_result_searches,
    demand_by_category,
    search_performance,
)


def saved_objects() -> list[Json]:
    """Every object of kibana/dashboards.ndjson: the Discover session, the dashboards, the Canvas workpad."""
    return [LATEST_SEARCHES, *(saved_dashboard(build()) for build in DASHBOARDS), kibana_canvas.workpad()]


def ndjson(objects: list[Json]) -> str:
    """One object per line, keys sorted (the Task 4.5 file format), so diffs stay readable."""
    return "".join(json.dumps(obj, sort_keys=True, ensure_ascii=False) + "\n" for obj in objects)
