"""`shop kibana import` without Kibana (Task 4.1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from conftest import REPO_ROOT

from shoptools import kibana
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


# Dashboards 1-6 of 04 §10 (Task 4.5).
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


def test_the_six_dashboards_are_there() -> None:
    titles = sorted(d["attributes"]["title"] for d in dashboards())
    assert [t.split(" · ")[0] for t in titles] == ["1", "2", "3", "4", "5", "6"]


def test_every_dashboard_has_the_default_filter_refresh_and_time() -> None:
    for board in dashboards():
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
        for ref in obj["references"]:
            if ref["type"] == "index-pattern":
                assert ref["id"] == "shop-events", obj["id"]
            else:
                assert ref["id"] in ids, (obj["id"], ref)


def test_no_runtime_fields_and_every_panel_has_a_title() -> None:
    text = (REPO_ROOT / "kibana" / "dashboards.ndjson").read_text(encoding="utf-8")
    assert "runtimeField" not in text and "runtime_mappings" not in text
    for board in dashboards():
        for panel in json.loads(board["attributes"]["panelsJSON"]):
            if panel["type"] == "search":
                continue  # a saved Discover session: its title and data view are checked above
            lens = panel["embeddableConfig"]["attributes"]
            assert lens["state"]["adHocDataViews"] == {}, "no ad-hoc data view"
            # Each panel title says what it measures and the unit (02 §4), in brackets.
            assert "(" in lens["title"], (board["id"], panel["panelIndex"])
