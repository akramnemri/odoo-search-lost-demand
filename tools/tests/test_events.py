"""The event definition files and the event tools, without Elasticsearch (Task 4.1)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import REPO_ROOT

from shoptools import events
from shoptools.events import EsResponse

TYPE_OF = {"text + `keyword` subfield (`ignore_above: 200`)": "text"}


def documented_fields() -> dict[str, str]:
    """field -> type, from the canonical table of docs/ai/04 §7."""
    text = (REPO_ROOT / "docs" / "ai" / "04_DATA_SEARCH_EVALUATION.md").read_text(encoding="utf-8")
    section = text.split("## 7. Event schema", 1)[1].split("**REES46", 1)[0]
    fields: dict[str, str] = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        names = re.findall(r"`([^`]+)`", cells[0]) if len(cells) == 4 else []
        if not names:
            continue
        if len(names) > 1:  # `search.filters.category_id` / `.brand` / ...: one type per name
            parent = names[0].rsplit(".", 1)[0]
            full = [names[0], *(parent + name for name in names[1:])]
            fields |= dict(zip(full, (kind.strip() for kind in cells[1].split("/")), strict=True))
        else:
            fields[names[0]] = TYPE_OF.get(cells[1], cells[1])
    return fields


def mapped_fields(properties: dict[str, Any], prefix: str = "") -> dict[str, str]:
    found: dict[str, str] = {}
    for name, field in properties.items():
        if "properties" in field:
            found |= mapped_fields(field["properties"], f"{prefix}{name}.")
        else:
            found[prefix + name] = field["type"]
    return found


def sample_fields(document: dict[str, Any], prefix: str = "") -> set[str]:
    found: set[str] = set()
    for name, value in document.items():
        found |= sample_fields(value, f"{prefix}{name}.") if isinstance(value, dict) else {prefix + name}
    return found


@pytest.fixture(scope="module")
def template() -> dict[str, Any]:
    return events.load_definition(REPO_ROOT, "index-template")


@pytest.fixture(scope="module")
def pipeline() -> dict[str, Any]:
    return events.load_definition(REPO_ROOT, "ingest-pipeline")


def test_the_mapping_is_the_documented_table(template: dict[str, Any]) -> None:
    assert mapped_fields(template["template"]["mappings"]["properties"]) == documented_fields()


def test_the_mapping_is_strict_everywhere(template: dict[str, Any]) -> None:
    mappings = template["template"]["mappings"]
    assert mappings["dynamic"] == "strict"
    # A nested "dynamic" would open a hole in the strict mapping.
    assert json.dumps(mappings["properties"]).count('"dynamic"') == 0


def test_the_template_settings(template: dict[str, Any]) -> None:
    settings = template["template"]["settings"]
    assert settings["index.number_of_replicas"] == 0
    assert settings["index.final_pipeline"] == events.PIPELINE
    assert settings["index.lifecycle.name"] == events.POLICY
    assert template["template"]["data_stream_options"] == {"failure_store": {"enabled": False}}


def test_no_phase_deletes_events() -> None:
    policy = events.load_definition(REPO_ROOT, "ilm-policy")["policy"]
    assert set(policy["phases"]) == {"hot"}
    assert set(policy["phases"]["hot"]["actions"]) == {"rollover"}


def test_the_pipeline_checks_the_documented_values(pipeline: dict[str, Any]) -> None:
    text = (REPO_ROOT / "docs" / "ai" / "04_DATA_SEARCH_EVALUATION.md").read_text(encoding="utf-8")
    scripts = {p["script"]["tag"]: p["script"] for p in pipeline["processors"] if "script" in p}
    for field, tag in (("event.type", "event-type"), ("source", "source"), ("traffic", "traffic")):
        [row] = re.findall(rf"^\| `{re.escape(field)}` \| keyword \| yes \| (.+) \|$", text, re.MULTILINE)
        assert scripts[tag]["params"]["allowed"] == re.findall(r"`(\w+)`", row), field
    assert tuple(scripts["event-type"]["params"]["allowed"]) == events.EVENT_TYPES


def test_the_pipeline_requires_the_documented_fields(pipeline: dict[str, Any]) -> None:
    text = (REPO_ROOT / "docs" / "ai" / "04_DATA_SEARCH_EVALUATION.md").read_text(encoding="utf-8")
    required = re.findall(r"^\| `([^`]+)` \| \w+ \| yes \|", text, re.MULTILINE)
    [source] = [
        p["script"]["source"] for p in pipeline["processors"] if p.get("script", {}).get("tag") == "required"
    ]
    checked, message = source.split("throw", 1)
    for field in required:
        path = "ctx['@timestamp']" if field == "@timestamp" else "ctx." + field.replace(".", "?.")
        assert path in checked, field
        assert field in message


def test_the_two_definition_versions_agree(template: dict[str, Any], pipeline: dict[str, Any]) -> None:
    assert pipeline["_meta"]["definition_version"] == events.definition_version(REPO_ROOT)


def test_refusals_are_scripts_with_fixed_messages(pipeline: dict[str, Any]) -> None:
    for processor in pipeline["processors"]:
        assert "fail" not in processor, "a fail processor answers HTTP 500, which senders retry"
        if "script" in processor:
            # One text between quotes, nothing added to it: no client value in an error or a log.
            assert re.search(
                r"IllegalArgumentException\('event refused: [^'+]+'\)", processor["script"]["source"]
            )


def test_samples_use_every_field_and_no_other() -> None:
    used: set[str] = set()
    for event_type in events.EVENT_TYPES:
        used |= sample_fields(events.sample_event(event_type))
    documented = set(documented_fields())
    assert used <= documented
    assert documented - used == {"event.ingested"}, "set by the pipeline, never sent"
    assert sample_fields(events.sample_rees46_event()) <= documented


def test_every_sample_has_its_own_id() -> None:
    first, second = events.sample_event("search"), events.sample_event("search")
    assert first["event"]["id"] != second["event"]["id"]
    with pytest.raises(ValueError, match="no sample"):
        events.sample_event("login")


def test_es_setup_applies_the_files_in_order() -> None:
    script = (REPO_ROOT / "docker" / "es-setup" / "setup.sh").read_text(encoding="utf-8")
    places = [
        script.index(part)
        for part in (
            f"PUT /_ilm/policy/{events.POLICY} @/elastic/events/ilm-policy.json",
            f"PUT /_ingest/pipeline/{events.PIPELINE} @/elastic/events/ingest-pipeline.json",
            f"PUT /_index_template/{events.TEMPLATE} @/elastic/events/index-template.json",
            f"PUT /_data_stream/{events.STREAM} ",
        )
    ]
    assert places == sorted(places)


def test_no_role_may_change_events() -> None:
    script = (REPO_ROOT / "docker" / "es-setup" / "setup.sh").read_text(encoding="utf-8")
    grants = re.findall(r'"names": \["shop-events"\], "privileges": \[([^\]]+)\]', script)
    assert len(grants) == 2
    for grant in grants:
        assert set(re.findall(r'"(\w+)"', grant)) <= {"create_doc", "read", "view_index_metadata"}
    assert '"shop-events*"' not in script


class FakeEs:
    def __init__(self, status: int = 201, hits: int = 1, http: int = 200) -> None:
        self.status, self.hits, self.http = status, hits, http
        self.sent: list[tuple[str, str, Any]] = []
        self.event: dict[str, Any] = {}

    def __call__(self, method: str, path: str, body: Any = None) -> EsResponse:
        self.sent.append((method, path, body))
        if "_bulk" in path:
            action, document = body.splitlines()
            self.event = json.loads(document)
            assert json.loads(action) == {"create": {"_id": self.event["event"]["id"]}}
            item = {"status": self.status}
            if self.status >= 300:
                item |= {"error": {"reason": "event refused: unknown source"}}
            return EsResponse(self.http, {"items": [{"create": item}]})
        source = self.event | {"event": self.event["event"] | {"ingested": "2026-12-01T10:00:00Z"}}
        return EsResponse(200, {"hits": {"hits": [{"_source": source}] * self.hits}})


def run_sample(fake: FakeEs) -> tuple[int, str]:
    output: list[str] = []
    return events.run_sample(Path(), output.append, fake), "".join(output)


def test_the_sample_command_sends_a_probe_to_the_stream() -> None:
    fake = FakeEs()
    code, output = run_sample(fake)
    assert code == 0
    assert fake.event["traffic"] == "probe"
    assert fake.event["event"]["id"] in output
    assert fake.sent[0][1].startswith("/shop-events/_bulk?require_data_stream=true")


@pytest.mark.parametrize(
    ("fake", "message"),
    [
        (FakeEs(status=400), "unknown source"),
        (FakeEs(http=403), "HTTP 403"),
        (FakeEs(hits=0), "found it 0 times"),
    ],
)
def test_the_sample_command_reports_a_failure(fake: FakeEs, message: str) -> None:
    code, output = run_sample(fake)
    assert code == 1
    assert message in output


def test_missing_password_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(events.EventsError, match="shop env init"):
        events.password_of(tmp_path, "SHOP_TOOLS_ES_PASSWORD")
