"""Building blocks for Kibana 9.5 saved objects (Task 4.8): Lens columns and panels, Vega, links.

`kibana_dashboards.py` describes the dashboards with these helpers; `shop kibana build` writes the result to
`kibana/dashboards.ndjson`. The stored shapes follow Kibana 9.5.5 (read in the running image, 2026-12-11):

- a Lens panel is panel type `vis` with the Lens document under `embeddableConfig.attributes` (as exported in
  Task 4.5); its data view is a reference named `<panel>:indexpattern-datasource-layer-<layer>`;
- a panel's description (the ⓘ next to its title) is `embeddableConfig.description`; its hidden title is
  `hidePanelTitles`, read by 9.5 through its pre-9.4 compatibility transform
  (`presentation-publishing/interfaces/titles/bwc/titles_transforms`);
- Vega is a by-value legacy visualization: panel type `legacy_vis`, `embeddableConfig.savedVis`;
- a links panel is panel type `links` with `layout` and `links`; each dashboard link names a reference
  `<panel>:<link ref name>` of type `dashboard` (`links-plugin/common/embeddable/transforms`);
- a collapsible section is an entry of the dashboard's `sections` (`title`, `collapsed`, `gridData` {i, y});
  a panel inside it has `gridData.sectionId` and its `y` counts from the top of the section
  (`dashboard-plugin/server/dashboard_saved_object/schema/v3`).

Formula columns are stored expanded, as Lens saves them: the formula column, a math column and one column per
part (`<id>X0`, `<id>X1`, `<id>X2`). Only ratios of two parts (`a / b`) are needed here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DATA_VIEW_ID = "shop-events"
RECORDS = "___records___"
PERCENT = {"id": "percent", "params": {"decimals": 1}}

Column = dict[str, Any]
Json = dict[str, Any]


# Columns -------------------------------------------------------------------------------------------------


def kql(query: str) -> Json:
    return {"query": query, "language": "kuery"}


def count(label: str, *, where: str | None = None, empty_as_null: bool = False) -> Column:
    column: Column = {
        "label": label,
        "customLabel": True,
        "dataType": "number",
        "operationType": "count",
        "isBucketed": False,
        "sourceField": RECORDS,
        "params": {"emptyAsNull": empty_as_null},
    }
    if where:
        column["filter"] = kql(where)
    return column


def unique_sessions(label: str, *, where: str | None = None, last: str | None = None) -> Column:
    column: Column = {
        "label": label,
        "customLabel": True,
        "dataType": "number",
        "operationType": "unique_count",
        "isBucketed": False,
        "sourceField": "session.id",
        "params": {"emptyAsNull": False},
    }
    if where:
        column["filter"] = kql(where)
    if last:
        column["reducedTimeRange"] = last
    return column


def percentile(label: str, field_name: str, value: int) -> Column:
    return {
        "label": label,
        "customLabel": True,
        "dataType": "number",
        "operationType": "percentile",
        "isBucketed": False,
        "sourceField": field_name,
        "params": {"percentile": value},
    }


def average(label: str, field_name: str, decimals: int = 1) -> Column:
    return {
        "label": label,
        "customLabel": True,
        "dataType": "number",
        "operationType": "average",
        "isBucketed": False,
        "sourceField": field_name,
        "params": {"emptyAsNull": True, "format": {"id": "number", "params": {"decimals": decimals}}},
    }


def static(label: str, value: float) -> Column:
    return {
        "label": label,
        "customLabel": True,
        "dataType": "number",
        "operationType": "static_value",
        "isBucketed": False,
        "isStaticValue": True,
        "references": [],
        "params": {"value": str(value)},
    }


def date_histogram(interval: str = "auto", *, empty_rows: bool = True) -> Column:
    return {
        "label": "@timestamp",
        "dataType": "date",
        "operationType": "date_histogram",
        "sourceField": "@timestamp",
        "isBucketed": True,
        "params": {"interval": interval, "includeEmptyRows": empty_rows, "dropPartials": False},
    }


def terms(label: str, field_name: str, order_by: str, size: int, *, other: bool = False) -> Column:
    return {
        "label": label,
        "customLabel": True,
        "dataType": "string",
        "operationType": "terms",
        "sourceField": field_name,
        "isBucketed": True,
        "params": {
            "size": size,
            "orderBy": {"type": "column", "columnId": order_by},
            "orderDirection": "desc",
            "otherBucket": other,
            "missingBucket": False,
            "parentFormat": {"id": "terms"},
            "include": [],
            "exclude": [],
            "includeIsRegex": False,
            "excludeIsRegex": False,
        },
    }


def filters(label: str, steps: list[tuple[str, str]]) -> Column:
    """One bucket per (label, KQL query)."""
    return {
        "label": label,
        "customLabel": True,
        "dataType": "string",
        "operationType": "filters",
        "isBucketed": True,
        "params": {"filters": [{"input": kql(query), "label": name} for name, query in steps]},
    }


def ratio(column_id: str, label: str, top: Column, bottom: Column, formula: str) -> dict[str, Column]:
    """A Lens formula `top / bottom` as Lens stores it: the formula, its math column and both parts.

    `top` and `bottom` must be the columns the formula text describes; the formula text is what the Lens
    editor shows, the parts are what Elasticsearch computes.
    """
    part = f"Part of {label}"
    first, second, math = f"{column_id}X0", f"{column_id}X1", f"{column_id}X2"
    return {
        column_id: {
            "label": label,
            "customLabel": True,
            "dataType": "number",
            "operationType": "formula",
            "isBucketed": False,
            "params": {"formula": formula, "isFormulaBroken": False, "format": PERCENT},
            "references": [math],
        },
        first: {**top, "label": part, "customLabel": True},
        second: {**bottom, "label": part, "customLabel": True},
        math: {
            "label": part,
            "customLabel": True,
            "dataType": "number",
            "operationType": "math",
            "isBucketed": False,
            "params": {
                "tinymathAst": {
                    "type": "function",
                    "name": "divide",
                    "args": [first, second],
                    "location": {"min": 0, "max": len(formula)},
                    "text": formula,
                }
            },
            "references": [first, second],
        },
    }


# Shared rates (04 §10): formula text and parts, so every panel computes them the same way -------------------

SEARCH = 'event.type : "search"'


def zero_result_share(column_id: str = "z") -> dict[str, Column]:
    return ratio(
        column_id,
        "Zero-result share",
        count("", where="search.result_count : 0", empty_as_null=True),
        count("", empty_as_null=True),
        "count(kql='search.result_count : 0') / count()",
    )


def fallback_rate(column_id: str = "f") -> dict[str, Column]:
    return ratio(
        column_id,
        "Fallback rate",
        count("", where='search.engine : "odoo_fallback"', empty_as_null=True),
        count("", empty_as_null=True),
        "count(kql='search.engine : \"odoo_fallback\"') / count()",
    )


def session_conversion(column_id: str, label: str, to_type: str, from_type: str) -> dict[str, Column]:
    to_query, from_query = f'event.type : "{to_type}"', f'event.type : "{from_type}"'
    return ratio(
        column_id,
        label,
        unique_sessions("", where=to_query),
        unique_sessions("", where=from_query),
        f"unique_count(session.id, kql='{to_query}') / unique_count(session.id, kql='{from_query}')",
    )


# Colours ----------------------------------------------------------------------------------------------------


def color_mapping(colors: dict[str, str]) -> Json:
    """Lens colour mapping: one fixed colour per term (Lens matches the exact word, case included)."""
    return {
        "assignments": [
            {
                "rules": [{"type": "match", "pattern": term, "matchCase": True, "matchEntireWord": True}],
                "color": {"type": "colorCode", "colorCode": color},
                "touched": True,
            }
            for term, color in colors.items()
        ],
        "specialAssignments": [{"rules": [{"type": "other"}], "color": {"type": "loop"}, "touched": False}],
        "paletteId": "default",
        "colorMode": {"type": "categorical"},
    }


def bands(steps: list[tuple[float, str]], top: float) -> Json:
    """Colour by value, in data units: each (start, colour) runs to the next start (the last to `top`)."""
    stops = [{"color": color, "stop": start} for start, color in steps]
    upper = [
        {"color": color, "stop": end}
        for (_, color), end in zip(steps, [s for s, _ in steps[1:]] + [top], strict=True)
    ]
    return {
        "type": "palette",
        "name": "custom",
        "params": {
            "name": "custom",
            "reverse": False,
            "rangeType": "number",
            "rangeMin": steps[0][0],
            "rangeMax": top,
            "progression": "fixed",
            "continuity": "none",
            "steps": len(steps),
            "maxSteps": 5,
            "colorStops": stops,
            "stops": upper,
        },
    }


# Panels -----------------------------------------------------------------------------------------------------


@dataclass
class Panel:
    """One dashboard panel: its stored form and the references it adds to the dashboard."""

    panel_id: str
    stored: Json
    references: list[Json] = field(default_factory=list)
    width: int = 24
    height: int = 10


def lens(
    panel_id: str,
    title: str,
    vis_type: str,
    visualization: Json,
    layers: dict[str, dict[str, Column]],
    *,
    query: str = "",
    width: int = 24,
    height: int = 10,
    order: dict[str, list[str]] | None = None,
    linked: dict[str, list[str]] | None = None,
    description: str = "",
) -> Panel:
    """A Lens panel. `layers` maps a layer id to its columns; `order` gives a layer's column order if not
    the dict order; `linked` marks a trend-line layer as linked to the main layer (Lens metric trend line);
    `description` is the panel's ⓘ text (what it counts, its unit, its caveats)."""
    order, linked = order or {}, linked or {}
    stored_layers: Json = {}
    for layer_id, columns in layers.items():
        layer: Json = {
            "columns": columns,
            "columnOrder": order.get(layer_id, list(columns)),
            "incompleteColumns": {},
            "sampling": 1,
        }
        if layer_id in linked:
            layer["linkToLayers"] = linked[layer_id]
        stored_layers[layer_id] = layer
    lens_refs = [
        {"type": "index-pattern", "id": DATA_VIEW_ID, "name": f"indexpattern-datasource-layer-{layer_id}"}
        for layer_id in layers
    ]
    attributes = {
        "title": title,
        "visualizationType": vis_type,
        "references": lens_refs,
        "state": {
            "visualization": visualization,
            "query": kql(query),
            "filters": [],
            "datasourceStates": {
                "formBased": {"layers": stored_layers},
                "indexpattern": {"layers": {}},
                "textBased": {"layers": {}},
            },
            "internalReferences": [],
            "adHocDataViews": {},
        },
        "version": 2,
    }
    stored = {
        "type": "vis",
        "version": "8.9.0",
        "panelIndex": panel_id,
        "embeddableConfig": {
            "attributes": attributes,
            "drilldowns": [],
            "enhancements": {},
            "type": "vis",
        },
    }
    if description:
        stored["embeddableConfig"]["description"] = description
    references = [{**ref, "name": f"{panel_id}:{ref['name']}"} for ref in lens_refs]
    return Panel(panel_id, stored, references, width, height)


def xy(
    layer_id: str,
    accessors: list[str],
    x: str,
    series: str,
    *,
    split: str | None = None,
    colors: dict[str, str] | None = None,
    series_colors: dict[str, str] | None = None,
    target: tuple[str, str] | None = None,
    y_title: str,
    x_title: str,
    legend: bool = True,
    value_labels: bool = False,
) -> Json:
    """An XY chart. `colors` colours the split terms; `series_colors` colours accessors (no split);
    `target` = (layer id, colour) adds a thin labelled horizontal line for the static column `target` of
    that layer; `value_labels` writes the value on each bar."""
    layer: Json = {
        "layerId": layer_id,
        "accessors": accessors,
        "position": "top",
        "seriesType": series,
        "showGridlines": False,
        "layerType": "data",
        "xAccessor": x,
    }
    if split:
        layer["splitAccessor"] = split
    if colors:
        layer["colorMapping"] = color_mapping(colors)
    if series_colors:
        layer["yConfig"] = [{"forAccessor": key, "color": color} for key, color in series_colors.items()]
    layers = [layer]
    if target:
        target_layer, target_color = target
        layers.append(
            {
                "layerId": target_layer,
                "layerType": "referenceLine",
                "accessors": ["target"],
                "yConfig": [
                    {
                        "forAccessor": "target",
                        "axisMode": "left",
                        "color": target_color,
                        "lineStyle": "solid",
                        "lineWidth": 1,
                        "textVisibility": True,
                        "iconPosition": "auto",
                    }
                ],
            }
        )
    return {
        "legend": {"isVisible": legend, "position": "top", "showSingleSeries": False},
        "valueLabels": "show" if value_labels else "hide",
        "pointVisibility": "never" if series == "line" else "auto",
        "gridlinesVisibilitySettings": {"x": False, "yLeft": True, "yRight": False},
        "axisTitlesVisibilitySettings": {"x": bool(x_title), "yLeft": bool(y_title), "yRight": False},
        "fittingFunction": "Zero",
        "preferredSeriesType": series,
        "layers": layers,
        "yTitle": y_title,
        "xTitle": x_title,
    }


def metric_tile(
    panel_id: str,
    title: str,
    columns: dict[str, Column],
    metric: str,
    *,
    query: str = "",
    subtitle: str,
    description: str,
    width: int = 12,
    height: int = 6,
) -> Panel:
    """A headline number (Lens metric). Neutral on purpose (Task 4.8 redesign): no fixed colour, icon or
    trend shading, so Kibana's light and dark themes colour it and nothing sits behind the number; targets
    are stated in the subtitle and shown in colour on the bullet gauges, trends on the charts."""
    layer = f"{panel_id}-layer"
    visualization: Json = {
        "layerId": layer,
        "layerType": "data",
        "metricAccessor": metric,
        "subtitle": subtitle,
        "showBar": False,
        "titlesTextAlign": "left",
        "valuesTextAlign": "left",
        "valueFontMode": "default",
    }
    tile = lens(
        panel_id,
        title,
        "lnsMetric",
        visualization,
        {layer: columns},
        query=query,
        width=width,
        height=height,
        description=description,
    )
    tile.stored["embeddableConfig"]["hidePanelTitles"] = True  # the tile shows its caption itself
    return tile


def gauge(
    panel_id: str,
    title: str,
    columns: dict[str, Column],
    metric: str,
    *,
    goal: float,
    top: float,
    palette: Json,
    query: str = "",
    description: str = "",
    width: int = 12,
    height: int = 6,
) -> Panel:
    """A horizontal bullet from 0 to `top` with a goal marker (static values, so the range is fixed); the
    palette colours the bands behind the bar (green under the target)."""
    layer_id = f"{panel_id}-layer"
    all_columns = {
        **columns,
        "min": static("Minimum", 0),
        "max": static("Maximum", top),
        "goal": static("Target", goal),
    }
    visualization = {
        "layerId": layer_id,
        "layerType": "data",
        "shape": "horizontalBullet",
        "ticksPosition": "bands",
        "labelMajorMode": "none",
        "metricAccessor": metric,
        "minAccessor": "min",
        "maxAccessor": "max",
        "goalAccessor": "goal",
        "colorMode": "palette",
        "palette": palette,
    }
    return lens(
        panel_id,
        title,
        "lnsGauge",
        visualization,
        {layer_id: all_columns},
        query=query,
        width=width,
        height=height,
        description=description,
    )


def datatable(
    panel_id: str,
    title: str,
    columns: dict[str, Column],
    shown: list[str],
    *,
    query: str = "",
    description: str = "",
    width: int = 24,
    height: int = 14,
) -> Panel:
    """A plain table (no cell colours: the redesign keeps tables quiet)."""
    layer_id = f"{panel_id}-layer"
    visualization = {
        "layerId": layer_id,
        "layerType": "data",
        "columns": [{"columnId": column_id} for column_id in shown],
        "rowHeight": "single",
        "headerRowHeight": "single",
    }
    return lens(
        panel_id,
        title,
        "lnsDatatable",
        visualization,
        {layer_id: columns},
        query=query,
        width=width,
        height=height,
        description=description,
    )


def _legacy_vis(panel_id: str, title: str, vis_type: str, params: Json, width: int, height: int) -> Panel:
    saved_vis = {
        "title": title,
        "description": "",
        "type": vis_type,
        "params": params,
        "uiState": {},
        "data": {"aggs": [], "searchSource": {"query": kql(""), "filter": []}},
    }
    stored = {
        "type": "legacy_vis",
        "panelIndex": panel_id,
        "embeddableConfig": {"savedVis": saved_vis, "enhancements": {}, "hidePanelTitles": True},
    }
    return Panel(panel_id, stored, [], width, height)


def vega(
    panel_id: str, title: str, spec: str, *, description: str = "", width: int = 24, height: int = 14
) -> Panel:
    panel = _legacy_vis(panel_id, title, "vega", {"spec": spec}, width, height)
    panel.stored["embeddableConfig"].pop("hidePanelTitles")
    panel.stored["embeddableConfig"]["title"] = title
    if description:
        panel.stored["embeddableConfig"]["description"] = description
    return panel


def links(
    panel_id: str,
    targets: list[tuple[str, str]],
    *,
    width: int = 48,
    height: int = 2,
    without_filters: frozenset[str] = frozenset(),
) -> Panel:
    """A horizontal links panel (the dashboards' tab bar); each link keeps the time range and the filters,
    except the links to the dashboards in `without_filters` (another data source: the filters would empty
    them). A link to the dashboard that shows it is drawn as the current tab."""
    stored_links, references = [], []
    for order, (label, dashboard_id) in enumerate(targets):
        keep_filters = dashboard_id not in without_filters
        ref_name = f"link_{order}_dashboard"
        stored_links.append(
            {
                "type": "dashboardLink",
                "label": label,
                "destinationRefName": ref_name,
                "options": {"open_in_new_tab": False, "use_filters": keep_filters, "use_time_range": True},
            }
        )
        references.append({"type": "dashboard", "id": dashboard_id, "name": f"{panel_id}:{ref_name}"})
    stored = {
        "type": "links",
        "panelIndex": panel_id,
        "embeddableConfig": {
            "layout": "horizontal",
            "links": stored_links,
            "hidePanelTitles": True,
            "enhancements": {},
        },
    }
    return Panel(panel_id, stored, references, width, height)


def saved_search(panel_id: str, search_id: str, *, width: int = 48, height: int = 15) -> Panel:
    stored = {
        "type": "search",
        "panelIndex": panel_id,
        "embeddableConfig": {"enhancements": {}},
        "panelRefName": f"panel_{panel_id}",
    }
    return Panel(
        panel_id, stored, [{"type": "search", "id": search_id, "name": f"panel_{panel_id}"}], width, height
    )
