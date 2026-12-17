"""`shop kibana import` without Kibana (Task 4.1), and the dashboards built as code (Task 4.8)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import REPO_ROOT

from shoptools import kibana, kibana_dashboards
from shoptools.kibana import KibanaError, Upload


def run(root: Path, answer: Any) -> tuple[int, str, list[Upload]]:
    output: list[str] = []
    sent: list[Upload] = []

    def send(upload: Upload) -> Any:
        sent.append(upload)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return kibana.run_import(root, output.append, send), "".join(output), sent


def test_the_upload_is_one_multipart_file() -> None:
    upload = kibana.multipart("a.ndjson", b'{"id":"x"}\n', boundary="b")
    assert upload.content_type == "multipart/form-data; boundary=b"
    assert upload.body.startswith(
        b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.ndjson"\r\n'
    )
    assert upload.body.endswith(b'\r\n\r\n{"id":"x"}\n\r\n--b--\r\n')


def test_every_file_is_sent_in_order(tmp_path: Path) -> None:
    (tmp_path / "kibana").mkdir()
    for name in ("b.ndjson", "a.ndjson", "README.md"):
        (tmp_path / "kibana" / name).write_text("{}\n", encoding="utf-8")
    code, output, sent = run(tmp_path, {"success": True, "successCount": 1})
    assert code == 0
    assert [b"a.ndjson" in sent[0].body, b"b.ndjson" in sent[1].body] == [True, True]
    assert output == "a.ndjson: 1 saved objects imported\nb.ndjson: 1 saved objects imported\n"


def test_a_refused_object_fails_the_command(tmp_path: Path) -> None:
    (tmp_path / "kibana").mkdir()
    (tmp_path / "kibana" / "a.ndjson").write_text("{}\n", encoding="utf-8")
    answer = {
        "success": False,
        "successCount": 0,
        "errors": [{"type": "dashboard", "id": "d1", "error": {"type": "missing_references"}}],
    }
    code, output, _ = run(tmp_path, answer)
    assert code == 1
    assert "refused: dashboard d1 (missing_references)" in output


def test_no_file_and_no_answer_are_clear_errors(tmp_path: Path) -> None:
    assert run(tmp_path, {})[0] == 1
    (tmp_path / "kibana").mkdir()
    (tmp_path / "kibana" / "a.ndjson").write_text("{}\n", encoding="utf-8")
    code, output, _ = run(tmp_path, KibanaError("Kibana does not answer"))
    assert code == 1
    assert "does not answer" in output


def test_the_data_view_reads_the_real_stream_only() -> None:
    lines = (REPO_ROOT / "kibana" / "data-views.ndjson").read_text(encoding="utf-8").splitlines()
    [view] = [json.loads(line) for line in lines]
    assert view["type"] == "index-pattern"
    assert view["id"] == "shop-events"
    assert view["attributes"]["title"] == "shop-events", "no wildcard: test streams stay out"
    assert view["attributes"]["timeFieldName"] == "@timestamp"


def test_data_views_are_imported_first(tmp_path: Path) -> None:
    (tmp_path / "kibana").mkdir()
    for name in ("dashboards.ndjson", "data-views.ndjson", "a.ndjson"):
        (tmp_path / "kibana" / name).write_text("{}\n", encoding="utf-8")
    _, output, _ = run(tmp_path, {"success": True, "successCount": 1})
    names = [line.split(":")[0] for line in output.splitlines()]
    assert names == ["data-views.ndjson", "a.ndjson", "dashboards.ndjson"]


def test_the_space_option_changes_the_url_and_is_checked() -> None:
    assert kibana.import_url().endswith(":5601/api/saved_objects/_import?overwrite=true")
    assert kibana.import_url("default") == kibana.import_url()
    assert kibana.import_url("import-check").endswith(
        ":5601/s/import-check/api/saved_objects/_import?overwrite=true"
    )
    for bad in ("Import", "a/b", "", "a b"):
        try:
            kibana.import_url(bad)
        except KibanaError as error:
            assert "not a Kibana space id" in str(error)
        else:
            raise AssertionError(bad)


def test_a_missing_space_is_refused_before_any_import() -> None:
    # Kibana 9.5 imports into a space that does not exist and nobody sees the objects (found in Task 4.8).
    asked: list[str] = []

    def status_of(path: str) -> int:
        asked.append(path)
        return 404

    with pytest.raises(kibana.KibanaError, match="no Kibana space 'import-check'"):
        kibana.check_space("import-check", status_of)
    assert asked == ["/api/spaces/space/import-check"]
    kibana.check_space("import-check", lambda _: 200)
    with pytest.raises(kibana.KibanaError, match="HTTP 403"):
        kibana.check_space("import-check", lambda _: 403)


# Dashboards 0-6 (Task 4.5, built as code since Task 4.8) and the Canvas wall screen (Task 4.8).
DEFAULT_FILTER = {
    "bool": {
        "filter": [{"term": {"source": "shop"}}],
        "must_not": [{"terms": {"traffic": ["eval", "probe"]}}],
    }
}


def saved_objects() -> list[dict[str, Any]]:
    lines = (REPO_ROOT / "kibana" / "dashboards.ndjson").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def dashboards() -> list[dict[str, Any]]:
    return [o for o in saved_objects() if o["type"] == "dashboard"]


def panels(board: dict[str, Any]) -> list[dict[str, Any]]:
    return json.loads(board["attributes"]["panelsJSON"])


def lens_panels(board: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in panels(board) if p["type"] == "vis"]


def test_the_file_is_what_the_code_builds() -> None:
    # The file is generated: an edit by hand, or a code change without `shop kibana build`, fails here.
    assert kibana.run_build(REPO_ROOT, check=True, write=lambda _: None) == 0


VOLUME_ID = "shop-dashboard-7-volume"


def shop_dashboards() -> list[dict[str, Any]]:
    return [d for d in dashboards() if d["id"] != VOLUME_ID]


def test_the_eight_dashboards_and_the_wall_screen_are_there() -> None:
    titles = sorted(d["attributes"]["title"] for d in dashboards())
    assert [t.split(" · ")[0] for t in titles] == ["0", "1", "2", "3", "4", "5", "6", "7"]
    [workpad] = [o for o in saved_objects() if o["type"] == "canvas-workpad"]
    assert workpad["id"] == "workpad-shop-wall-screen"
    assert (workpad["attributes"]["width"], workpad["attributes"]["height"]) == (1920, 1080)


def test_every_shop_dashboard_has_the_default_filter_refresh_and_time() -> None:
    for board in shop_dashboards():
        attributes = board["attributes"]
        source = json.loads(attributes["kibanaSavedObjectMeta"]["searchSourceJSON"])
        [shop_filter] = source["filter"]
        assert shop_filter["query"] == DEFAULT_FILTER, board["id"]
        assert shop_filter["meta"]["alias"] == "source: shop and not traffic: (eval or probe)"
        assert shop_filter["meta"]["disabled"] is False
        assert shop_filter["meta"]["negate"] is False
        assert attributes["refreshInterval"] == {"pause": False, "value": 5000}, board["id"]
        assert attributes["timeRestore"] is True
        assert attributes["timeFrom"].startswith("now-")


def test_objects_reference_only_the_shop_events_view_and_each_other() -> None:
    ids = {o["id"] for o in saved_objects()}
    for obj in saved_objects():
        names = [ref["name"] for ref in obj["references"]]
        assert len(names) == len(set(names)), obj["id"]
        for ref in obj["references"]:
            if ref["type"] == "index-pattern":
                assert ref["id"] == "shop-events", obj["id"]
            else:
                assert ref["id"] in ids, (obj["id"], ref)


def test_every_lens_panel_reads_the_data_view_with_a_reference() -> None:
    for board in dashboards():
        names = {ref["name"] for ref in board["references"]}
        for panel in lens_panels(board):
            lens = panel["embeddableConfig"]["attributes"]
            for layer in lens["state"]["datasourceStates"]["formBased"]["layers"]:
                assert f"{panel['panelIndex']}:indexpattern-datasource-layer-{layer}" in names, (
                    board["id"],
                    layer,
                )


def test_no_runtime_fields_and_every_chart_has_a_short_title_and_a_description() -> None:
    text = (REPO_ROOT / "kibana" / "dashboards.ndjson").read_text(encoding="utf-8")
    assert "runtimeField" not in text and "runtime_mappings" not in text
    for board in dashboards():
        for panel in lens_panels(board):
            lens = panel["embeddableConfig"]["attributes"]
            assert lens["state"]["adHocDataViews"] == {}, "no ad-hoc data view"
        # Task 4.8 redesign: short titles; what a panel counts, its unit and caveats go in the description
        # (the ⓘ next to the title, 02 §4 units rule).
        for panel in panels(board):
            if panel["type"] not in {"vis", "legacy_vis"}:
                continue
            config = panel["embeddableConfig"]
            title = config.get("attributes", {}).get("title") or config.get("title")
            where = (board["id"], panel["panelIndex"])
            assert title and len(title) <= 40 and "(" not in title, where
            assert len(config.get("description", "")) >= 30, where


def test_formula_columns_are_stored_whole() -> None:
    # A formula column needs its math column and both parts, or Lens shows "formula broken".
    for board in dashboards():
        for panel in lens_panels(board):
            state = panel["embeddableConfig"]["attributes"]["state"]
            for layer in state["datasourceStates"]["formBased"]["layers"].values():
                columns = layer["columns"]
                assert set(layer["columnOrder"]) == set(columns), (board["id"], panel["panelIndex"])
                for column in columns.values():
                    for ref in column.get("references", []):
                        assert ref in columns, (board["id"], panel["panelIndex"], ref)


def test_every_dashboard_starts_with_the_same_tab_bar_and_no_text_band() -> None:
    ids = {d["id"] for d in dashboards()}
    bars = []
    for board in dashboards():
        stored = panels(board)
        assert all(
            p["type"] != "legacy_vis" or p["embeddableConfig"]["savedVis"]["type"] == "vega" for p in stored
        )
        [nav] = [p for p in stored if p["panelIndex"] == "nav"]
        assert (nav["gridData"]["x"], nav["gridData"]["y"], nav["gridData"]["w"]) == (0, 0, 48), board["id"]
        config = nav["embeddableConfig"]
        assert config["layout"] == "horizontal"
        targets = [ref["id"] for ref in board["references"] if ref["name"].startswith("nav:")]
        assert set(targets) == ids, board["id"]  # all eight: the current one is drawn as the current tab
        by_ref = {
            ref["name"].split(":")[1]: ref["id"]
            for ref in board["references"]
            if ref["name"].startswith("nav:")
        }
        for link in config["links"]:
            target = by_ref[link["destinationRefName"]]
            # Filters pass between shop dashboards only: the other source's filter would empty the target.
            crosses = (board["id"] == VOLUME_ID) != (target == VOLUME_ID)
            expected = {"open_in_new_tab": False, "use_filters": not crosses, "use_time_range": True}
            assert link["options"] == expected, (board["id"], target)
        bars.append([link["label"] for link in config["links"]])
        assert len(board["attributes"]["description"]) > 100, "the old band text lives in the description"
    assert all(bar == bars[0] for bar in bars)


def test_the_overview_sections_hold_their_panels() -> None:
    [overview] = [d for d in dashboards() if d["id"] == "shop-dashboard-0-overview"]
    sections = overview["attributes"]["sections"]
    assert [s["title"] for s in sections] == ["Activity", "Searches", "Demand and performance"]
    section_ids = {s["gridData"]["i"] for s in sections}
    used = {p["gridData"].get("sectionId") for p in panels(overview)} - {None}
    assert used == section_ids, "every section has panels, and panels only name existing sections"
    top_height = max(
        p["gridData"]["y"] + p["gridData"]["h"] for p in panels(overview) if "sectionId" not in p["gridData"]
    )
    assert min(s["gridData"]["y"] for s in sections) >= top_height, "sections start below the top panels"


def test_panels_never_overlap_and_stay_in_the_grid() -> None:
    for board in dashboards():
        by_section: dict[str | None, list[dict[str, int]]] = {}
        for panel in panels(board):
            grid = panel["gridData"]
            assert grid["x"] >= 0 and grid["x"] + grid["w"] <= 48, (board["id"], panel["panelIndex"])
            by_section.setdefault(grid.get("sectionId"), []).append(grid)
        for grids in by_section.values():
            for i, a in enumerate(grids):
                for b in grids[i + 1 :]:
                    apart = (
                        a["x"] + a["w"] <= b["x"]
                        or b["x"] + b["w"] <= a["x"]
                        or a["y"] + a["h"] <= b["y"]
                        or b["y"] + b["h"] <= a["y"]
                    )
                    assert apart, (board["id"], a["i"], b["i"])


def test_tiles_are_neutral_gauges_are_bullets_and_tables_are_plain() -> None:
    kinds = set()
    for board in dashboards():
        for panel in lens_panels(board):
            lens = panel["embeddableConfig"]["attributes"]
            visualization = lens["state"]["visualization"]
            kinds.add(lens["visualizationType"])
            where = (board["id"], panel["panelIndex"])
            if lens["visualizationType"] == "lnsMetric":
                # Kibana's light or dark theme colours the tile: no fixed colour, palette or icon.
                assert not {"color", "palette", "icon", "applyColorTo"} & set(visualization), where
            if lens["visualizationType"] == "lnsGauge":
                assert visualization["shape"] == "horizontalBullet", where
            if lens["visualizationType"] == "lnsDatatable":
                assert all(set(column) == {"columnId"} for column in visualization["columns"]), where
            assert lens["visualizationType"] != "lnsPie", "no donut: engines have no colour set for it"
    assert {"lnsMetric", "lnsGauge", "lnsDatatable", "lnsXY"} <= kinds


def colour_assignments(board: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    for panel in lens_panels(board):
        layers = panel["embeddableConfig"]["attributes"]["state"]["visualization"].get("layers", [])
        for layer in layers:
            for assignment in layer.get("colorMapping", {}).get("assignments", []):
                [rule] = assignment["rules"]
                term, colour = rule["pattern"], assignment["color"]["colorCode"]
                assert found.setdefault(term, colour) == colour, f"{term} has two colours in {board['id']}"
    return found


def test_one_colour_per_event_type_and_traffic_everywhere() -> None:
    expected = {**kibana_dashboards.EVENT_COLORS, **kibana_dashboards.TRAFFIC_COLORS}
    seen: dict[str, str] = {}
    for board in dashboards():
        for term, colour in colour_assignments(board).items():
            assert colour == expected[term], (board["id"], term)
            seen[term] = colour
    assert set(kibana_dashboards.EVENT_COLORS) <= set(seen)
    assert set(kibana_dashboards.TRAFFIC_COLORS) <= set(seen)


def test_the_funnel_uses_one_hue_darkest_first() -> None:
    spec = json.loads(kibana_dashboards.funnel_spec())
    ramp = spec["encoding"]["color"]["scale"]["range"]
    assert ramp == kibana_dashboards.FUNNEL_RAMP and len(ramp) == 4
    assert ramp == sorted(ramp), "hex grows with lightness inside one blue hue"


def test_the_vega_funnel_keeps_the_dashboard_filters_and_time_range() -> None:
    spec = json.loads(kibana_dashboards.funnel_spec())
    query = spec["data"]["url"]["body"]["query"]["bool"]
    assert query["must"] == ["%dashboard_context-must_clause%"]
    assert query["must_not"] == ["%dashboard_context-must_not_clause%"]
    assert "%dashboard_context-filter_clause%" in query["filter"]
    assert {"range": {"@timestamp": {"%timefilter%": True}}} in query["filter"]
    assert {"terms": {"event.type": ["search", "click", "add_to_cart", "purchase"]}} in query["filter"]
    assert spec["data"]["url"]["index"] == "shop-events"


def test_the_wall_screen_reads_only_shop_traffic() -> None:
    [workpad] = [o for o in saved_objects() if o["type"] == "canvas-workpad"]
    expressions = [e["expression"] for e in workpad["attributes"]["pages"][0]["elements"]]
    queries = [e for e in expressions if "esql query=" in e]
    assert len(queries) == 9
    for expression in queries:
        assert 'source == \\"shop\\" AND traffic NOT IN (\\"eval\\", \\"probe\\")' in expression


def test_the_volume_dashboard_reads_rees46_events_only() -> None:
    """Task 7.4 (04 §10, dashboard 7): filter source: rees46, 30 s refresh, last 30 days, three panels."""
    [board] = [d for d in dashboards() if d["id"] == VOLUME_ID]
    attributes = board["attributes"]
    [rees46_filter] = json.loads(attributes["kibanaSavedObjectMeta"]["searchSourceJSON"])["filter"]
    assert rees46_filter["query"] == {"bool": {"filter": [{"term": {"source": "rees46"}}]}}
    assert rees46_filter["meta"]["alias"] == "source: rees46"
    assert attributes["refreshInterval"] == {"pause": False, "value": 30000}
    assert attributes["timeFrom"] == "now-30d"
    titles = [p["embeddableConfig"]["attributes"]["title"] for p in lens_panels(board)]
    assert titles == ["Replayed events by type", "Stored events", "Top categories"]
    over_time = lens_panels(board)[0]["embeddableConfig"]["attributes"]["state"]
    [layer] = over_time["datasourceStates"]["formBased"]["layers"].values()
    histogram = layer["columns"]["t"]
    assert histogram["params"]["interval"] == "auto"  # decision B2: replay time is compressed
    assert "source" not in json.dumps(over_time["query"]), "the dashboard filter selects the source"
