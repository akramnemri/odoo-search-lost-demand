"""The Kibana dashboards as code (Task 4.8; dashboards 1-6 of 04 §10 first built in Task 4.5).

`uv run shop kibana build` writes `kibana/dashboards.ndjson` from this file; `uv run shop kibana import`
sends it to Kibana. Eight dashboards: "0 · Overview" (headline tiles, then the key panels of 1-6 in
collapsible sections), dashboards 1-6, and "7 · Volume" (REES46 replay, Task 7.4). Dashboards 0-6 keep the
Task 4.5 rules: the filter `source: shop and not traffic: (eval or probe)`, auto-refresh 5 s, its own time
range, indexed fields only. Dashboard 7 filters `source: rees46` and refreshes every 30 s (its panels read
millions of events); the tab bar's links into and out of it do not carry filters.

Design (Task 4.8 redesign, 2026-12-12, after the academic supervisor's review; mockups: report kit S4.17):
no text band, a slim tab bar of links instead; short panel titles, with what a panel counts, its unit and its
caveats in the panel description (the ⓘ next to the title) and the dashboard description; neutral headline
tiles (Kibana's theme colours them, light or dark); one accent colour; categorical colours only where a
chart splits by event type or traffic type; status colours only on the bullet gauges, against a target.

Colours (validated with the dataviz palette checker, 2026-12-12, on Kibana's light panel #ffffff AND its
dark panel #0b1628, so one set serves both themes): the six event types, in this order; the three traffic
types; a one-hue blue ramp for the ordered funnel steps. Engines are not colour-coded: no four colours pass
on every pair (a donut puts every pair side by side), so searches by engine is a labelled bar chart.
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

BLUE, ORANGE, AQUA, YELLOW, VIOLET, PINK = "#338ced", "#e76624", "#00a888", "#d28e05", "#9a7ff0", "#e2649a"
ACCENT = BLUE
EVENT_COLORS = {
    "search": BLUE,
    "click": ORANGE,
    "add_to_cart": AQUA,
    "purchase": YELLOW,
    "product_view": VIOLET,
    "remove_from_cart": PINK,
}
TRAFFIC_COLORS = {"human": BLUE, "virtual": ORANGE, "replay": AQUA}
LATENCY_COLORS = {"p50": BLUE, "p95": ORANGE}
FUNNEL_RAMP = ["#1b64be", "#257de0", "#519ced", "#84b9f3"]  # one hue, darkest first
STATUS_GOOD, STATUS_WARNING, STATUS_CRITICAL = "#0aac23", "#fbb315", "#dc3c3d"
TARGET_LINE = "#8a94a6"  # ≥ 3:1 on both panels

# Display targets (supervisor, 2026-12-11): shown on gauges and charts, not evaluation targets.
ZERO_RESULT_TARGET, ZERO_RESULT_TOP = 0.10, 0.20
FALLBACK_TARGET, FALLBACK_TOP = 0.01, 0.02


BAND_ALPHA = "40"  # 25 % opacity: quiet bands behind the bullet's bar, on both themes


def lower_is_better(target: float, top: float) -> Json:
    """Bullet bands: green up to the target, amber up to twice the target, red above."""
    steps = [(0, STATUS_GOOD), (target, STATUS_WARNING), (min(2 * target, top), STATUS_CRITICAL)]
    return k.bands([(start, colour + BAND_ALPHA) for start, colour in steps], top)


# Shared texts -----------------------------------------------------------------------------------------------

DEFAULT_FILTER = {
    "bool": {
        "filter": [{"term": {"source": "shop"}}],
        "must_not": [{"terms": {"traffic": ["eval", "probe"]}}],
    }
}
DEFAULT_FILTER_LABEL = "source: shop and not traffic: (eval or probe)"
SYNTHETIC = "Categories, prices and stock levels are synthetic (added to Amazon ESCI products)."
PRODUCT_EVENTS = "event.type : (product_view or click or add_to_cart or purchase or remove_from_cart)"
SEARCH = k.SEARCH
COMMON = (
    f"Shop traffic only (filter {DEFAULT_FILTER_LABEL}); auto-refresh 5 s; the tab bar keeps the time range "
    "and filters."
)


@dataclass
class Section:
    title: str
    rows: list[list[Panel | list[Panel]]]
    collapsed: bool = False


@dataclass
class Dashboard:
    dashboard_id: str
    title: str
    description: str
    time_from: str
    rows: list[list[Panel | list[Panel]]]
    sections: list[Section] = field(default_factory=list)
    filter: Json = field(default_factory=lambda: DEFAULT_FILTER)
    filter_label: str = DEFAULT_FILTER_LABEL
    refresh_ms: int = 5000


def _place(
    rows: Sequence[Sequence[Panel | list[Panel]]], section_id: str | None = None
) -> tuple[list[Json], list[Json], int]:
    """Lay rows out left to right, top to bottom; a list in a row is a column of panels stacked at the same
    x (as wide as its first panel). Returns stored panels, their references and the height."""
    stored, references, y = [], [], 0
    for row in rows:
        x, row_height = 0, 0
        for item in row:
            column = item if isinstance(item, list) else [item]
            top = y
            for panel in column:
                grid = {"x": x, "y": top, "w": panel.width, "h": panel.height, "i": panel.panel_id}
                if section_id:
                    grid["sectionId"] = section_id
                stored.append({**panel.stored, "gridData": grid})
                references.extend(panel.references)
                top += panel.height
            x += column[0].width
            row_height = max(row_height, top - y)
        if x > 48:
            raise ValueError(f"row wider than the 48-column grid at y={y}")
        y += row_height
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
                    "alias": board.filter_label,
                    "type": "custom",
                    "key": "query",
                    "value": json.dumps(board.filter),
                    "disabled": False,
                    "negate": False,
                    "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.filter[0].meta.index",
                },
                "query": board.filter,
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
        "refreshInterval": {"pause": False, "value": board.refresh_ms},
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


# Tab bar ----------------------------------------------------------------------------------------------------

OVERVIEW_ID = "shop-dashboard-0-overview"
BOARD_IDS = {
    0: (OVERVIEW_ID, "0 · Overview"),
    1: ("shop-dashboard-1-live-activity", "1 · Live activity"),
    2: ("shop-dashboard-2-purchase-funnel", "2 · Purchase funnel"),
    3: ("shop-dashboard-3-top-searches", "3 · Top searches"),
    4: ("shop-dashboard-4-zero-result-searches", "4 · Zero-result searches"),
    5: ("shop-dashboard-5-demand-by-category", "5 · Demand by category"),
    6: ("shop-dashboard-6-search-performance", "6 · Search performance"),
    7: ("shop-dashboard-7-volume", "7 · Volume"),
}
VOLUME_ID = BOARD_IDS[7][0]
SHOP_BOARD_IDS = frozenset(board_id for number, (board_id, _) in BOARD_IDS.items() if number != 7)
WORKPAD_ID = kibana_canvas.WORKPAD_ID


def tab_bar(*, on_volume: bool = False) -> list[Panel]:
    """The same links panel on every dashboard: all eight, the current one drawn as the current tab. The
    shop filter would empty dashboard 7 and its own would empty the others: links between them keep the
    time range only."""
    targets = [(label.split(" · ")[1], board_id) for board_id, label in BOARD_IDS.values()]
    without = SHOP_BOARD_IDS if on_volume else frozenset({VOLUME_ID})
    return [k.links("nav", targets, without_filters=without)]


# Panels shared by the overview and dashboards 1-6 -----------------------------------------------------------


def events_over_time(panel_id: str, interval: str, title: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    return k.lens(
        panel_id,
        title,
        "lnsXY",
        k.xy(
            layer,
            ["n"],
            "t",
            "line",
            split="ty",
            colors=EVENT_COLORS,
            y_title="Events",
            x_title="",
        ),
        {
            layer: {
                "ty": k.terms("Event type", "event.type", "n", 10),
                "t": k.date_histogram(interval),
                "n": k.count("Events"),
            }
        },
        description="Shop events per time interval (count), one line per event type.",
        width=width,
        height=height,
    )


def active_sessions(panel_id: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    visualization = {
        "layerId": layer,
        "layerType": "data",
        "metricAccessor": "s",
        "subtitle": "Last 5 minutes",
        "titlesTextAlign": "left",
        "valuesTextAlign": "left",
    }
    tile = k.lens(
        panel_id,
        "Active sessions",
        "lnsMetric",
        visualization,
        {layer: {"s": k.unique_sessions("Active sessions", last="5m")}},
        description="Unique anonymous session IDs with at least one event in the last 5 minutes.",
        width=width,
        height=height,
    )
    tile.stored["embeddableConfig"]["hidePanelTitles"] = True  # the metric shows its caption itself
    return tile


def searches_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Searches",
        {"n": k.count("Searches")},
        "n",
        query=SEARCH,
        subtitle="Shop searches",
        description="Shop searches in the time range (count), with the trend over the range.",
        width=width,
    )


def zero_result_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Zero-result share",
        k.zero_result_share("z"),
        "z",
        query=SEARCH,
        subtitle=f"Target ≤ {ZERO_RESULT_TARGET:.0%}",
        description=(
            "Share of searches that showed the shopper no result (% of searches). Display target ≤ 10 %, "
            "not an evaluation target."
        ),
        width=width,
    )


def fallback_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Fallback rate",
        k.fallback_rate("f"),
        "f",
        query=SEARCH,
        subtitle=f"Target ≤ {FALLBACK_TARGET:.0%}",
        description=(
            "Share of searches answered by Odoo's own search because Elasticsearch did not answer "
            "(% of searches). Display target ≤ 1 %."
        ),
        width=width,
    )


def conversion_tile(panel_id: str, *, width: int = 12) -> Panel:
    return k.metric_tile(
        panel_id,
        "Search to purchase",
        k.session_conversion("c", "Search to purchase", "purchase", "search"),
        "c",
        subtitle="Sessions that searched and bought",
        description=(
            "Sessions with a purchase / sessions with a search (% of searching sessions). Order not checked: "
            "the ordered funnel is on dashboard 2."
        ),
        width=width,
    )


def zero_result_gauge(panel_id: str, *, width: int, height: int) -> Panel:
    return k.gauge(
        panel_id,
        "Zero-result share against target",
        k.zero_result_share("z"),
        "z",
        goal=ZERO_RESULT_TARGET,
        top=ZERO_RESULT_TOP,
        palette=lower_is_better(ZERO_RESULT_TARGET, ZERO_RESULT_TOP),
        query=SEARCH,
        description=(
            "Zero-result share (% of searches) on a 0-20 % scale. Marker: the 10 % display target. "
            "Bands: green up to the target, amber up to twice it, red above."
        ),
        width=width,
        height=height,
    )


def fallback_gauge(panel_id: str, *, width: int, height: int) -> Panel:
    return k.gauge(
        panel_id,
        "Fallback rate against target",
        k.fallback_rate("f"),
        "f",
        goal=FALLBACK_TARGET,
        top=FALLBACK_TOP,
        palette=lower_is_better(FALLBACK_TARGET, FALLBACK_TOP),
        query=SEARCH,
        description=(
            "Fallback rate (% of searches) on a 0-2 % scale. Marker: the 1 % display target. "
            "Bands: green up to the target, amber up to twice it, red above."
        ),
        width=width,
        height=height,
    )


def conversion_table(panel_id: str, *, width: int, height: int) -> Panel:
    columns: dict[str, k.Column] = {
        "tr": k.terms("Traffic", "traffic", "s", 5),
        "s": k.unique_sessions("Sessions"),
    }
    columns |= k.session_conversion("c1", "Search → click", "click", "search")
    columns |= k.session_conversion("c2", "Click → cart", "add_to_cart", "click")
    columns |= k.session_conversion("c3", "Cart → purchase", "purchase", "add_to_cart")
    columns |= k.session_conversion("c4", "Search → purchase", "purchase", "search")
    return k.datatable(
        panel_id,
        "Step conversion by traffic type",
        columns,
        ["tr", "s", "c1", "c2", "c3", "c4"],
        description=(
            "Unique sessions per traffic type, and the share of sessions that did one step that also did the "
            "next (% of sessions). Order not checked."
        ),
        width=width,
        height=height,
    )


def top_queries(panel_id: str, size: int, *, width: int, height: int) -> Panel:
    return k.datatable(
        panel_id,
        "Top searches",
        {
            "q": k.terms("Query", "search.query_normalized", "n", size),
            "n": k.count("Searches"),
            "s": k.unique_sessions("Sessions"),
            "r": k.average("Avg. results", "search.result_count"),
        },
        ["q", "n", "s", "r"],
        query=SEARCH,
        description=(
            "Most frequent normalized queries (04 §8.1): searches (count), distinct sessions, and the "
            "average number of results shown after Odoo's re-filtering."
        ),
        width=width,
        height=height,
    )


def zero_result_queries(panel_id: str, size: int, *, width: int, height: int) -> Panel:
    return k.datatable(
        panel_id,
        "Zero-result queries",
        {
            "q": k.terms("Query", "search.query_normalized", "n", size),
            "n": k.count("Searches"),
            "s": k.unique_sessions("Sessions"),
        },
        ["q", "n", "s"],
        query=f"{SEARCH} and search.result_count : 0",
        description="Normalized queries that showed no result: searches (count) and distinct sessions.",
        width=width,
        height=height,
    )


def top_categories(panel_id: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    return k.lens(
        panel_id,
        "Add to cart and purchase by category",
        "lnsXY",
        k.xy(
            layer,
            ["a", "pu"],
            "c",
            "bar_horizontal",
            series_colors={"a": EVENT_COLORS["add_to_cart"], "pu": EVENT_COLORS["purchase"]},
            y_title="Events",
            x_title="",
        ),
        {
            layer: {
                "c": k.terms("Category", "product.category", "a", 10),
                "a": k.count("Add to cart", where='event.type : "add_to_cart"'),
                "pu": k.count("Purchase", where='event.type : "purchase"'),
            }
        },
        query="event.type : (add_to_cart or purchase)",
        description=f"Add-to-cart and purchase-line events per category (count), top 10. {SYNTHETIC}",
        width=width,
        height=height,
    )


def out_of_stock_demand(panel_id: str, *, width: int, height: int) -> Panel:
    return k.datatable(
        panel_id,
        "Demand on out-of-stock products",
        {
            "r": k.terms("Product (ESCI ID)", "product.ref", "n", 20),
            "c": k.terms("Category", "product.category", "n", 1),
            "n": k.count("Events"),
            "v": k.count("Views", where='event.type : "product_view"'),
            "kl": k.count("Clicks", where='event.type : "click"'),
            "s": k.unique_sessions("Sessions"),
        },
        ["r", "c", "n", "v", "kl", "s"],
        query=f"({PRODUCT_EVENTS}) and product.in_stock : false",
        description=f"Product events while out of stock (count), top 20 products. {SYNTHETIC}",
        width=width,
        height=height,
    )


def took_percentiles(panel_id: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    return k.lens(
        panel_id,
        "Search time",
        "lnsXY",
        k.xy(
            layer,
            ["p50", "p95"],
            "t",
            "line",
            series_colors=LATENCY_COLORS,
            y_title="ms",
            x_title="",
        ),
        {
            layer: {
                "t": k.date_histogram(empty_rows=False),
                "p50": k.percentile("p50", "search.took_ms", 50),
                "p95": k.percentile("p95", "search.took_ms", 95),
            }
        },
        query=SEARCH,
        description="Elasticsearch query time (took, ms), median and 95th percentile. Absent on fallback.",
        width=width,
        height=height,
    )


def searches_by_engine(panel_id: str, *, width: int, height: int) -> Panel:
    layer = f"{panel_id}-layer"
    return k.lens(
        panel_id,
        "Searches by engine",
        "lnsXY",
        k.xy(
            layer,
            ["n"],
            "e",
            "bar_horizontal",
            series_colors={"n": ACCENT},
            y_title="Searches",
            x_title="",
            legend=False,
            value_labels=True,
        ),
        {layer: {"e": k.terms("Engine", "search.engine", "n", 10), "n": k.count("Searches")}},
        query=SEARCH,
        description=(
            "Searches per engine (count). es_tuned_stock and es_plain: Elasticsearch; odoo: Odoo's own "
            "search by setting; odoo_fallback: Elasticsearch did not answer."
        ),
        width=width,
        height=height,
    )


def rate_over_time(
    panel_id: str,
    title: str,
    columns: dict[str, k.Column],
    metric: str,
    target: float,
    description: str,
    *,
    width: int,
    height: int,
) -> Panel:
    """A rate per interval in the accent colour, with its display target as a thin labelled line
    (intervals without searches skipped)."""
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
            series_colors={metric: ACCENT},
            target=(target_layer, TARGET_LINE),
            y_title="% of searches",
            x_title="",
            legend=False,
        ),
        {
            layer: {"t": k.date_histogram(empty_rows=False), **columns},
            target_layer: {"target": target_column},
        },
        query=SEARCH,
        order={layer: ["t", metric, *[c for c in columns if c != metric]]},
        description=description,
        width=width,
        height=height,
    )


# The ordered funnel (Vega) ----------------------------------------------------------------------------------

FUNNEL_STEPS = ["search", "click", "add_to_cart", "purchase"]
FUNNEL_LABELS = ["Search", "Click a result", "Add to cart", "Purchase"]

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
    """Vega-Lite: one bar per step from a common left edge, in a one-hue ramp (darkest first). The numbers sit
    in the y-axis label, two lines per step (step name; sessions and % of the step before): Kibana themes
    Vega axes for light and dark mode, not text marks. Traffic types are added up (dashboard 2 splits
    them)."""
    names = "[" + ", ".join(f"'{text}'" for text in FUNNEL_LABELS) + "][datum.step]"
    spec = {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "data": {"url": funnel_query(), "format": {"property": "aggregations.funnel.value"}},
        "transform": [
            {"aggregate": [{"op": "sum", "field": "sessions", "as": "n"}], "groupby": ["step"]},
            {"joinaggregate": [{"op": "max", "field": "n", "as": "first"}]},
            {"window": [{"op": "lag", "field": "n", "as": "previous"}], "sort": [{"field": "step"}]},
            {"calculate": names, "as": "name"},
            {"calculate": "datum.first > 0 ? datum.n / datum.first : 0", "as": "of_first"},
            {
                "calculate": "datum.step == 0 ? 1 : (datum.previous > 0 ? datum.n / datum.previous : 0)",
                "as": "of_previous",
            },
            {
                "calculate": (
                    "datum.name + '|' + format(datum.n, ',') + ' sessions'"
                    " + (datum.step > 0 ? ' · ' + format(datum.of_previous, '.0%')"
                    " + ' of previous' : '')"
                ),
                "as": "label",
            },
        ],
        "mark": {"type": "bar", "cornerRadiusEnd": 4, "height": {"band": 0.55}},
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
                    "labelLimit": 220,
                    "labelPadding": 12,
                    "ticks": False,
                    "domain": False,
                },
            },
            "x": {"field": "n", "type": "quantitative", "axis": None, "scale": {"domainMin": 0}},
            "color": {
                "field": "step",
                "type": "ordinal",
                "scale": {"domain": [0, 1, 2, 3], "range": FUNNEL_RAMP},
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
        "Purchase funnel",
        funnel_spec(),
        description=(
            "Ordered funnel (unique sessions): a session counts at a step only after doing the step "
            "before it, in that order. Percent: of the sessions at the previous step."
        ),
        width=width,
        height=height,
    )


# Dashboards -------------------------------------------------------------------------------------------------


def overview() -> Dashboard:
    tiles = [searches_tile("t1"), zero_result_tile("t2"), fallback_tile("t3"), conversion_tile("t4")]
    return Dashboard(
        OVERVIEW_ID,
        BOARD_IDS[0][1],
        "Every shop search, click, add-to-cart and purchase, live from Elasticsearch: headline numbers, then "
        "one section per theme; the tabs open the full dashboards. Display targets: zero-result share "
        f"≤ 10 %, fallback rate ≤ 1 % (not evaluation targets). Wall screen: Canvas workpad {WORKPAD_ID}. "
        f"{SYNTHETIC} {COMMON}",
        "now-7d",
        [tab_bar(), tiles],
        [
            Section(
                "Activity",
                [
                    [
                        events_over_time("a1", "auto", "Events over time", width=30, height=13),
                        vega_funnel("f1", width=18, height=13),
                    ]
                ],
            ),
            Section(
                "Searches",
                [
                    [
                        top_queries("q1", 6, width=19, height=12),
                        zero_result_queries("q2", 6, width=13, height=12),
                        [
                            zero_result_gauge("q3", width=16, height=6),
                            fallback_gauge("q4", width=16, height=6),
                        ],
                    ]
                ],
            ),
            Section(
                "Demand and performance",
                [[top_categories("d1", width=24, height=13), took_percentiles("p1", width=24, height=13)]],
            ),
        ],
    )


def live_activity() -> Dashboard:
    return Dashboard(
        BOARD_IDS[1][0],
        BOARD_IDS[1][1],
        "FR7 dashboard 1 (04 §10). What shoppers do right now: sessions active in the last 5 minutes, "
        f"headline numbers, events per minute by type, the latest searches. {COMMON}",
        "now-15m",
        [
            tab_bar(),
            [
                active_sessions("p2", width=12, height=6),
                searches_tile("t1"),
                zero_result_tile("t2"),
                conversion_tile("t3"),
            ],
            [events_over_time("p1", "1m", "Events per minute", width=48, height=13)],
            [k.saved_search("p3", "shop-latest-searches")],
        ],
    )


def purchase_funnel() -> Dashboard:
    layer = "p1-layer"
    steps = [
        (label, f'event.type : "{step}"') for label, step in zip(FUNNEL_LABELS, FUNNEL_STEPS, strict=True)
    ]
    unordered = k.lens(
        "p1",
        "Sessions per step by traffic type",
        "lnsXY",
        k.xy(
            layer,
            ["s"],
            "st",
            "bar_stacked",
            split="tr",
            colors=TRAFFIC_COLORS,
            y_title="Sessions",
            x_title="",
        ),
        {
            layer: {
                "st": k.filters("Step", steps),
                "tr": k.terms("Traffic", "traffic", "s", 5),
                "s": k.unique_sessions("Sessions"),
            }
        },
        order={layer: ["st", "tr", "s"]},
        description=(
            "Unique sessions that did each step in the time range, by traffic type. Order not checked: a "
            "session that buys without searching first counts here, not in the ordered funnel."
        ),
        width=24,
        height=15,
    )
    return Dashboard(
        BOARD_IDS[2][0],
        BOARD_IDS[2][1],
        "FR7 dashboard 2. How many sessions go from a search to a click, a cart and a purchase. Left: the "
        "ordered funnel (Vega; a step counts only after the step before it). Right and below: unordered "
        f"counts by traffic type (Lens). {COMMON}",
        "now-7d",
        [
            tab_bar(),
            [vega_funnel("v1", width=24, height=15), unordered],
            [conversion_table("p2", width=48, height=6)],
        ],
    )


def top_searches() -> Dashboard:
    distinct = k.metric_tile(
        "t2",
        "Distinct queries",
        {"u": {**k.unique_sessions("Distinct queries"), "sourceField": "search.query_normalized"}},
        "u",
        query=SEARCH,
        subtitle="After normalization",
        description="Distinct normalized queries (unique count, 04 §8.1).",
        width=16,
    )
    average = k.metric_tile(
        "t3",
        "Results per search",
        {"r": k.average("Results per search", "search.result_count")},
        "r",
        query=SEARCH,
        subtitle="Average shown",
        description="Average number of results shown per search, after Odoo's re-filtering.",
        width=16,
    )
    return Dashboard(
        BOARD_IDS[3][0],
        BOARD_IDS[3][1],
        "FR7 dashboard 3. What shoppers search for: the most frequent normalized queries (04 §8.1), with "
        f"sessions and results shown. {COMMON}",
        "now-7d",
        [
            tab_bar(),
            [searches_tile("t1", width=16), distinct, average],
            [top_queries("p1", 25, width=48, height=20)],
        ],
    )


def zero_result_searches() -> Dashboard:
    zero = f"{SEARCH} and search.result_count : 0"
    count_tile = k.metric_tile(
        "t2",
        "Zero-result searches",
        {"n": k.count("Zero-result searches")},
        "n",
        query=zero,
        subtitle="No result shown",
        description="Searches that showed the shopper no result (count).",
        width=12,
    )
    sessions_tile = k.metric_tile(
        "t3",
        "Sessions affected",
        {"s": k.unique_sessions("Sessions affected")},
        "s",
        query=zero,
        subtitle="With a zero-result search",
        description="Unique sessions with at least one zero-result search.",
        width=12,
    )
    count_layer = "p3-layer"
    zero_count = k.lens(
        "p3",
        "Zero-result searches over time",
        "lnsXY",
        k.xy(
            count_layer,
            ["n"],
            "t",
            "bar",
            series_colors={"n": ACCENT},
            y_title="Searches",
            x_title="",
            legend=False,
        ),
        {count_layer: {"t": k.date_histogram(), "n": k.count("Zero-result searches")}},
        query=zero,
        description="Zero-result searches per time interval (count).",
        width=24,
        height=13,
    )
    return Dashboard(
        BOARD_IDS[4][0],
        BOARD_IDS[4][1],
        "FR7 dashboard 4. Searches that showed nothing: the first sign of lost demand (04 §8). Zero "
        f"results = no result shown to the shopper. Display target ≤ 10 % (not an evaluation "
        f"target). {COMMON}",
        "now-7d",
        [
            tab_bar(),
            [zero_result_tile("t1"), count_tile, sessions_tile, zero_result_gauge("g1", width=12, height=6)],
            [
                rate_over_time(
                    "p2",
                    "Zero-result share over time",
                    k.zero_result_share("z"),
                    "z",
                    ZERO_RESULT_TARGET,
                    "Zero-result share per interval (% of searches), with the 10 % display target.",
                    width=48,
                    height=12,
                ),
            ],
            [zero_result_queries("p1", 25, width=24, height=13), zero_count],
        ],
    )


def demand_by_category() -> Dashboard:
    layer = "p1-layer"
    over_time = k.lens(
        "p1",
        "Product events by category over time",
        "lnsXY",
        k.xy(layer, ["n"], "t", "bar_stacked", split="c", y_title="Events", x_title=""),
        {
            layer: {
                "c": k.terms("Category", "product.category", "n", 5, other=True),
                "t": k.date_histogram(),
                "n": k.count("Events"),
            }
        },
        query=PRODUCT_EVENTS,
        description=f"Product events per interval and category (count): top 5, then Other. {SYNTHETIC}",
        width=48,
        height=14,
    )
    return Dashboard(
        BOARD_IDS[5][0],
        BOARD_IDS[5][1],
        "FR7 dashboard 5. Where demand goes: product events by category, the categories people add to cart "
        f"and buy, and demand on products that are out of stock. {SYNTHETIC} {COMMON}",
        "now-7d",
        [
            tab_bar(),
            [over_time],
            [top_categories("p2", width=24, height=16), out_of_stock_demand("p3", width=24, height=16)],
        ],
    )


def search_performance() -> Dashboard:
    p95 = k.metric_tile(
        "t1",
        "Search time p95",
        {
            "p": {
                **k.percentile("Search time p95", "search.took_ms", 95),
                "params": {
                    "percentile": 95,
                    "format": {"id": "number", "params": {"decimals": 0, "suffix": " ms"}},
                },
            }
        },
        "p",
        query=SEARCH,
        subtitle="Elasticsearch took",
        description="95th percentile of Elasticsearch's query time (took, ms). Absent on fallback.",
        width=16,
    )
    return Dashboard(
        BOARD_IDS[6][0],
        BOARD_IDS[6][1],
        "FR7 dashboard 6. How fast Elasticsearch answers, and how often the shop falls back to Odoo's own "
        "search. took_ms is Elasticsearch's took (absent on fallback). Display target: fallback rate ≤ 1 % "
        f"(not an evaluation target). {COMMON}",
        "now-7d",
        [
            tab_bar(),
            [p95, fallback_tile("t2", width=16), fallback_gauge("g1", width=16, height=6)],
            [took_percentiles("p1", width=32, height=14), searches_by_engine("p2", width=16, height=14)],
            [
                rate_over_time(
                    "p3",
                    "Fallback rate over time",
                    k.fallback_rate("f"),
                    "f",
                    FALLBACK_TARGET,
                    "Searches answered by the Odoo fallback per interval (% of searches), 1 % target.",
                    width=48,
                    height=12,
                )
            ],
        ],
    )


# Dashboard 7 (Task 7.4): the REES46 replay -----------------------------------------------------------------

VOLUME_FILTER = {"bool": {"filter": [{"term": {"source": "rees46"}}]}}
VOLUME_FILTER_LABEL = "source: rees46"
COMPRESSED = (
    "Time is replay time: the replay shifts 2019 to the moment it sends an event and compresses it by its "
    "speed (at speed 200 one hour of 2019 takes 18 s), so the interval is Kibana's automatic one, not an "
    "hour."
)


def volume() -> Dashboard:
    over_layer = "v1-layer"
    over_time = k.lens(
        "v1",
        "Replayed events by type",
        "lnsXY",
        k.xy(
            over_layer,
            ["n"],
            "t",
            "bar_stacked",
            split="ty",
            colors=EVENT_COLORS,
            y_title="Events",
            x_title="",
        ),
        {
            over_layer: {
                "ty": k.terms("Event type", "event.type", "n", 10),
                "t": k.date_histogram(),
                "n": k.count("Events"),
            }
        },
        description=f"REES46 events per interval (count), stacked by event type. {COMPRESSED}",
        width=48,
        height=14,
    )
    total = k.metric_tile(
        "t1",
        "Stored events",
        {"n": k.count("Stored events")},
        "n",
        subtitle="REES46, in the time range",
        description=(
            "REES46 events stored in the event stream in the time range (count, every replay run). "
            "Target of 04 §11.5: at least 10 million."
        ),
        width=16,
    )
    categories_layer = "v2-layer"
    categories = k.lens(
        "v2",
        "Top categories",
        "lnsXY",
        k.xy(
            categories_layer,
            ["n"],
            "c",
            "bar_horizontal",
            series_colors={"n": ACCENT},
            y_title="Events",
            x_title="",
            legend=False,
        ),
        {
            categories_layer: {
                "c": k.terms("Category", "product.category", "n", 10),
                "n": k.count("Events"),
            }
        },
        description=(
            "REES46 events per product category (count), top 10. The category is REES46's category_code, or "
            "its category_id when the code is empty (04 §7)."
        ),
        width=32,
        height=16,
    )
    return Dashboard(
        VOLUME_ID,
        BOARD_IDS[7][1],
        "FR12 dashboard 7. The REES46 events replayed into the event stream (Task 7.3 replay, Task 7.4 "
        f"volume run): how many are stored, of which types, in which categories. {COMPRESSED} Filter "
        f"{VOLUME_FILTER_LABEL}; auto-refresh 30 s; the tab bar keeps the time range only. Not shop traffic: "
        "the lost-demand job and dashboards 0-6 leave these events out.",
        "now-30d",
        [tab_bar(on_volume=True), [over_time], [total, categories]],
        filter=VOLUME_FILTER,
        filter_label=VOLUME_FILTER_LABEL,
        refresh_ms=30_000,
    )


LATEST_SEARCHES = {
    "type": "search",
    "id": "shop-latest-searches",
    "attributes": {
        "title": "Latest searches",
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
    volume,
)


def saved_objects() -> list[Json]:
    """Every object of kibana/dashboards.ndjson: the Discover session, the dashboards, the Canvas workpad."""
    return [LATEST_SEARCHES, *(saved_dashboard(build()) for build in DASHBOARDS), kibana_canvas.workpad()]


def ndjson(objects: list[Json]) -> str:
    """One object per line, keys sorted (the Task 4.5 file format), so diffs stay readable."""
    return "".join(json.dumps(obj, sort_keys=True, ensure_ascii=False) + "\n" for obj in objects)
