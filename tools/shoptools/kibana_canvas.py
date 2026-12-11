"""The Canvas wall screen "Shop live — wall screen" (Task 4.8), built as code like the dashboards.

One 1920 × 1080 page for a big screen in full-screen mode: five headline tiles, searches over time,
events by type,
the latest searches and the top zero-result queries. Every element reads Elasticsearch with ES|QL (free on the
Basic license) over the last 24 hours, with the dashboards' filter (`source == "shop"`, no `eval` or `probe`
traffic). The time window is inside each query, so the screen needs no time picker. Canvas refreshes the page
on the interval chosen in View › Auto refresh (Kibana does not store it in the workpad).

Colours: the dark steps of the same palette as the dashboards (dataviz reference palette, dark surface).
"""

from __future__ import annotations

from typing import Any

Json = dict[str, Any]

WORKPAD_ID = "workpad-shop-wall-screen"
WIDTH, HEIGHT = 1920, 1080
SURFACE, TILE, TEXT, MUTED = "#191919", "#262626", "#efefef", "#9c9c9c"
DARK = {
    "search": "#338ced",
    "add_to_cart": "#e76624",
    "click": "#00a888",
    "product_view": "#d28e05",
    "remove_from_cart": "#e24d8b",
    "purchase": "#0aac23",
}
VIOLET, RED = "#9887ef", "#eb6263"
STATUS_GOOD, STATUS_WARNING, STATUS_CRITICAL = "#0aac23", "#fbb315", "#dc3c3d"
FONT = "'Inter', 'Open Sans', Helvetica, Arial, sans-serif"

SHOP_24H = (
    'FROM shop-events | WHERE @timestamp > NOW() - 24 hours AND source == "shop" '
    'AND traffic NOT IN ("eval", "probe")'
)
SEARCH_RATES = (
    f'{SHOP_24H} AND event.type == "search" '
    "| STATS searches = COUNT(*), zero = SUM(CASE(search.result_count == 0, 1, 0)), "
    'fallback = SUM(CASE(search.engine == "odoo_fallback", 1, 0)) '
    "| EVAL zero_share = CASE(searches == 0, 0.0, zero * 1.0 / searches), "
    "fallback_rate = CASE(searches == 0, 0.0, fallback * 1.0 / searches)"
)


def quoted(text: str) -> str:
    """A Canvas expression string literal."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def esql(query: str) -> str:
    return f"kibana\n| selectFilter\n| esql query={quoted(query)}"


def font(size: int, color: str, weight: str = "normal", align: str = "left") -> str:
    return (
        f"{{font family={quoted(FONT)} size={size} color={quoted(color)} weight={quoted(weight)} "
        f"align={quoted(align)} lHeight={int(size * 1.15)}}}"
    )


def tile_render(accent: str) -> str:
    css = f".canvasRenderEl {{ border-left: 8px solid {accent}; border-radius: 10px; }}"
    return (
        f'| render containerStyle={{containerStyle backgroundColor={quoted(TILE)} borderRadius="10px" '
        f'padding="18px"}} css={quoted(css)}'
    )


def status_color(target: float) -> str:
    """Green at or under the target, amber up to twice it, red above (the number is the context)."""
    return (
        f"{{switch case={{case if={{lte {target}}} then={quoted(STATUS_GOOD)}}} "
        f"case={{case if={{lte {2 * target}}} then={quoted(STATUS_WARNING)}}} "
        f"default={quoted(STATUS_CRITICAL)}}}"
    )


def metric(query: str, column: str, label: str, number_format: str, accent: str, value_color: str) -> str:
    return (
        f"{esql(query)}\n| math {quoted(column)}\n"
        f"| metric {quoted(label)} metricFormat={quoted(number_format)}\n"
        f'  metricFont={{font family={quoted(FONT)} size=84 weight="bold" align="left" lHeight=92 '
        f"color={value_color}}}\n"
        f"  labelFont={font(18, MUTED)}\n"
        f"{tile_render(accent)}"
    )


def markdown(text: str, size: int, color: str, weight: str = "normal") -> str:
    return f"markdown {quoted(text)} font={font(size, color, weight)}\n| render"


def element(index: int, left: int, top: int, width: int, height: int, expression: str) -> Json:
    return {
        "id": f"element-shop-wall-{index:02d}",
        "position": {"left": left, "top": top, "width": width, "height": height, "angle": 0, "parent": None},
        "expression": expression,
        "filter": None,
    }


def panel_render() -> str:
    css = (
        ".canvasRenderEl { border-radius: 10px; } "
        f".canvasDataTable__th {{ color: {MUTED}; border-bottom: 1px solid #383838; }} "
        f".canvasDataTable__td {{ color: {TEXT}; padding: 6px 8px; }}"
    )
    return (
        f'| render containerStyle={{containerStyle backgroundColor={quoted(TILE)} borderRadius="10px" '
        f'padding="16px"}} css={quoted(css)}'
    )


def elements() -> list[Json]:
    margin, gap = 48, 24
    tile_width = (WIDTH - 2 * margin - 4 * gap) // 5
    tiles = [
        metric(
            f'{SHOP_24H} AND event.type == "search" | STATS n = COUNT(*)',
            "n",
            "Searches",
            "0,0",
            DARK["search"],
            quoted(TEXT),
        ),
        metric(
            SEARCH_RATES,
            "zero_share",
            "Zero results · target ≤ 10 %",
            "0.0%",
            DARK["product_view"],
            status_color(0.10),
        ),
        metric(SEARCH_RATES, "fallback_rate", "Fallback · target ≤ 1 %", "0.0%", RED, status_color(0.01)),
        metric(
            f'{SHOP_24H} AND event.type == "purchase" | STATS n = COUNT_DISTINCT(order.id)',
            "n",
            "Orders",
            "0,0",
            DARK["purchase"],
            quoted(TEXT),
        ),
        metric(
            'FROM shop-events | WHERE @timestamp > NOW() - 5 minutes AND source == "shop" '
            'AND traffic NOT IN ("eval", "probe") | STATS n = COUNT_DISTINCT(session.id)',
            "n",
            "Sessions · last 5 min",
            "0,0",
            VIOLET,
            quoted(TEXT),
        ),
    ]
    by_type = " ".join(
        f"seriesStyle={{seriesStyle label={quoted(name)} color={quoted(color)} bars=0.7}}"
        for name, color in DARK.items()
    )
    searches_over_time = (
        esql(
            f'{SHOP_24H} AND event.type == "search" '
            "| STATS n = COUNT(*) BY t = BUCKET(@timestamp, 30 minutes) | SORT t"
        )
        + '\n| pointseries x="t" y="n"'
        + "\n| plot defaultStyle="
        + f"{{seriesStyle lines=3 bars=0 points=5 fill=0.25 color={quoted(DARK['search'])}}}"
        + f" legend=false font={font(14, MUTED)}\n"
        + panel_render()
    )
    events_by_type = (
        esql(f"{SHOP_24H} | STATS n = COUNT(*) BY type = event.type | SORT n DESC")
        + '\n| pointseries x="type" y="n" color="type"'
        + f"\n| plot defaultStyle={{seriesStyle bars=0.7 lines=0 points=0}} {by_type}"
        + f" legend=false font={font(14, MUTED)}\n"
        + panel_render()
    )
    latest = (
        esql(
            f'{SHOP_24H} AND event.type == "search" | SORT @timestamp DESC | LIMIT 7 '
            '| EVAL time = DATE_FORMAT("HH:mm:ss", @timestamp) '
            "| KEEP time, search.query, search.result_count, search.engine "
            "| RENAME search.query AS query, search.result_count AS results, search.engine AS engine"
        )
        + f"\n| table paginate=false perPage=8 font={font(18, TEXT)}\n"
        + panel_render()
    )
    zero = (
        esql(
            f'{SHOP_24H} AND event.type == "search" AND search.result_count == 0 '
            "| STATS searches = COUNT(*), sessions = COUNT_DISTINCT(session.id) "
            "BY query = search.query_normalized "
            "| SORT searches DESC | LIMIT 8"
        )
        + f"\n| table paginate=false perPage=8 font={font(18, TEXT)}\n"
        + panel_render()
    )
    title_css = f".canvasMarkdown h1 {{ font-size: 54px; color: {TEXT}; margin: 0; }}"
    title = (
        f"markdown {quoted('# Shop live — search & lost demand')} font={font(20, TEXT, 'bold')}"
        f"\n| render css={quoted(title_css)}"
    )
    found = [
        element(1, margin, 28, 1300, 110, title),
        element(
            2,
            1372,
            40,
            500,
            90,
            markdown(
                "Last 24 hours · shop traffic only (no eval, no probe)  \n"
                "Categories, prices and stock are **synthetic** · ES|QL on the Basic license",
                16,
                MUTED,
            ),
        ),
    ]
    for index, expression in enumerate(tiles):
        found.append(
            element(3 + index, margin + index * (tile_width + gap), 160, tile_width, 210, expression)
        )
    found += [
        element(8, margin, 400, 1100, 330, searches_over_time),
        element(9, margin + 1100 + gap, 400, WIDTH - 2 * margin - 1100 - gap, 330, events_by_type),
        element(10, margin, 754, 1100, 290, latest),
        element(11, margin + 1100 + gap, 754, WIDTH - 2 * margin - 1100 - gap, 290, zero),
    ]
    return found


def labels() -> list[Json]:
    """Captions above the charts and tables (Canvas charts have no title of their own)."""
    captions = [
        (12, 48, 376, "SEARCHES PER 30 MINUTES"),
        (13, 1172, 376, "EVENTS BY TYPE"),
        (14, 48, 730, "LATEST SEARCHES"),
        (15, 1172, 730, "TOP ZERO-RESULT QUERIES"),
    ]
    return [
        element(i, left, top, 600, 24, markdown(text, 14, MUTED, "bold")) for i, left, top, text in captions
    ]


def workpad() -> Json:
    return {
        "type": "canvas-workpad",
        "id": WORKPAD_ID,
        "attributes": {
            "name": "Shop live — wall screen",
            "width": WIDTH,
            "height": HEIGHT,
            "page": 0,
            "css": f".canvasPage {{ background: {SURFACE}; }}",
            "variables": [],
            "colors": [*DARK.values(), VIOLET, RED, TEXT, MUTED, SURFACE],
            "isWriteable": True,
            "assets": {},
            "pages": [
                {
                    "id": "page-shop-wall-1",
                    "style": {"background": SURFACE},
                    "transition": {},
                    "elements": elements() + labels(),
                    "groups": [],
                }
            ],
        },
        "references": [],
        "managed": False,
        "coreMigrationVersion": "8.8.0",
    }
