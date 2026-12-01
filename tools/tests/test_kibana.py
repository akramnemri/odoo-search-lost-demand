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
