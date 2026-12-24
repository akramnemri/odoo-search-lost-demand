"""`shop eval hide`: take a hidden set out of the shop for a detection campaign, and put it back (Task 8.0c,
E2).

Protocol §4 and §5.3: for each hidden query, every product that is its Exact match is unpublished.
Unpublished products stay in Odoo and in the product index (`published: false`); shoppers cannot find or
open them.

What is changed is written to `results/hide-<set>-<UTC time>/hide.json` **before** the first write, so an
interrupted command can always be reverted. Only products that were published are changed, and the revert
publishes exactly those. The record also says from when to when the set was hidden: `shop eval detection`
checks it against the run it scores.

The test set stays closed until the configuration is frozen (Task 8.1): hiding `hidden-test` needs the
freeze tag.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shoptools import catalog_import, events, odoodb, snapshot
from shoptools.data import slice_builder

HIDDEN_DEV, HIDDEN_TEST, NONE = "hidden-dev", "hidden-test", "none"
HIDDEN_SETS = (HIDDEN_DEV, HIDDEN_TEST)
FREEZE_TAG = "m8-freeze"  # set on the commit of Task 8.1
PRODUCT_ALIAS = "shop-products"
ID_MAP_FILE = "odoo_id_map.parquet"
RECORD_FILE = "hide.json"
TEMPLATE = "product.template"
BATCH = 200
INDEX_TIMEOUT_S = 600.0
POLL_S = 1.0

Call = Callable[[str, str, dict[str, Any]], Any]


class DetectionEvalError(Exception):
    """The command cannot go on; the message says what to do."""


@dataclass
class HideRecord:
    hidden_set: str
    template_ids: list[int]  # the products this command changed: published before
    already_unpublished: list[int]
    started_at: str  # before the first write
    applied_at: str = ""  # every product is hidden, in Odoo and in the index
    reverting_at: str = ""  # before the first write of the revert
    reverted_at: str = ""
    checksums: dict[str, str] = field(default_factory=dict)
    git: str = ""


def utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_frozen(repo_root: Path) -> bool:
    """The freeze tag exists and the working copy contains it."""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", f"refs/tags/{FREEZE_TAG}", "HEAD"],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def require_freeze(repo_root: Path, what: str) -> None:
    if not is_frozen(repo_root):
        raise DetectionEvalError(
            f"{what} is closed until the configuration freeze (Task 8.1, protocol §8): no tag "
            f"{FREEZE_TAG} here"
        )


def checked_files(repo_root: Path, names: Sequence[str]) -> dict[str, str]:
    """SHA-256 of slice files, equal to the ones the slice manifest recorded."""
    processed = repo_root / slice_builder.PROCESSED_DIR
    try:
        outputs = json.loads((processed / "slice-manifest.json").read_text(encoding="utf-8"))["outputs"]
        checksums = {name: hashlib.sha256((processed / name).read_bytes()).hexdigest() for name in names}
    except (OSError, ValueError, KeyError) as error:
        raise DetectionEvalError(f"slice unreadable ({error}): run `uv run shop data build-slice`") from error
    changed = [name for name in names if checksums[name] != outputs.get(name, {}).get("sha256")]
    if changed:
        raise DetectionEvalError(f"{', '.join(changed)} do not match the slice manifest: rebuild the slice")
    return checksums


def read_rows(repo_root: Path, name: str) -> list[dict[str, Any]]:
    import pyarrow.parquet as pq  # only here: the rules need no pyarrow

    path = repo_root / slice_builder.PROCESSED_DIR / name
    try:
        return pq.read_table(path).to_pylist()
    except FileNotFoundError as error:
        raise DetectionEvalError(
            f"{path} is missing: build the slice and import the catalog first"
        ) from error


def template_ids(repo_root: Path) -> dict[str, int]:
    """ESCI product ID -> Odoo template ID (written by the catalog import)."""
    return {str(row["product_id"]): int(row["template_id"]) for row in read_rows(repo_root, ID_MAP_FILE)}


def records(repo_root: Path) -> list[tuple[Path, HideRecord]]:
    found = []
    for path in sorted((repo_root / "results").glob(f"hide-*/{RECORD_FILE}")):
        try:
            found.append((path, HideRecord(**json.loads(path.read_text(encoding="utf-8")))))
        except (ValueError, TypeError) as error:
            raise DetectionEvalError(f"unreadable hide record {path}: {error}") from error
    return found


def open_records(repo_root: Path) -> list[tuple[Path, HideRecord]]:
    return [(path, record) for path, record in records(repo_root) if not record.reverted_at]


def hidden_during(all_records: Sequence[HideRecord], start: str, end: str) -> str:
    """The set hidden during the whole of [start, end], or "none"; an error when it changed in between."""
    overlapping = [
        record
        for record in all_records
        if record.started_at <= end and not (record.reverted_at and record.reverted_at < start)
    ]
    if not overlapping:
        return NONE
    if len(overlapping) == 1:
        record = overlapping[0]
        applied = record.applied_at and record.applied_at <= start
        if applied and not (record.reverting_at and record.reverting_at < end):
            return record.hidden_set
    raise DetectionEvalError(
        f"products were being hidden or put back between {start} and {end}: this run cannot be scored"
    )


def _save(path: Path, record: HideRecord) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(asdict(record), indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def select_products(call: Call, wanted: dict[str, int]) -> tuple[list[int], list[int]]:
    """(published, already unpublished) template IDs of `wanted`, checked against the product codes."""
    rows: dict[int, dict[str, Any]] = {}
    ids = sorted(set(wanted.values()))
    for start in range(0, len(ids), BATCH):
        body = {
            "domain": [["id", "in", ids[start : start + BATCH]]],
            "fields": ["default_code", "is_published"],
        }
        rows.update({int(row["id"]): row for row in call(TEMPLATE, "search_read", body)})
    wrong = [
        product
        for product, template in sorted(wanted.items())
        if template not in rows or rows[template]["default_code"] != product
    ]
    if wrong:
        raise DetectionEvalError(
            f"{len(wrong)} products are not where {ID_MAP_FILE} says (first: {wrong[0]}): is the baseline "
            "catalog restored? Nothing was changed"
        )
    published = [template for template in ids if rows[template]["is_published"]]
    return published, [template for template in ids if not rows[template]["is_published"]]


def set_published(call: Call, ids: Sequence[int], published: bool) -> None:
    for start in range(0, len(ids), BATCH):
        body = {"ids": list(ids[start : start + BATCH]), "vals": {"is_published": published}}
        call(TEMPLATE, "write", body)


def wait_for_index(
    es: events.EsCall,
    ids: Sequence[int],
    published: bool,
    timeout: float = INDEX_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Until the product index shows every one of `ids` as (un)published."""
    body = {
        "query": {
            "bool": {"filter": [{"terms": {"template_id": list(ids)}}, {"term": {"published": published}}]}
        }
    }
    deadline = clock() + timeout
    while True:
        answer = es("POST", f"/{PRODUCT_ALIAS}/_count", body)
        if answer.status != 200:
            raise DetectionEvalError(f"the product index does not answer: HTTP {answer.status}")
        count = int(answer.body["count"])
        if count == len(ids):
            return
        if clock() >= deadline:
            raise DetectionEvalError(
                f"after {timeout:.0f} s the index follows for {count} of {len(ids)} products only: "
                "check `uv run shop index check`"
            )
        sleep(POLL_S)


@dataclass
class HideEnvironment:
    """What the command talks to; tests replace it with fakes."""

    call: Call
    es: events.EsCall
    now: Callable[[], datetime] = lambda: datetime.now(UTC)


def _real_environment(repo_root: Path) -> HideEnvironment:
    return HideEnvironment(
        catalog_import.json2_caller(repo_root),
        events.es_caller("shop_tools", events.password_of(repo_root, "SHOP_TOOLS_ES_PASSWORD")),
    )


def apply_set(repo_root: Path, hidden_set: str, env: HideEnvironment) -> Path:
    if hidden_set not in HIDDEN_SETS:
        raise DetectionEvalError(f"no hidden set {hidden_set!r}: {', '.join(HIDDEN_SETS)}")
    if hidden_set == HIDDEN_TEST:
        require_freeze(repo_root, "hidden-test")
    still_open = open_records(repo_root)
    if still_open:
        raise DetectionEvalError(
            f"{still_open[0][1].hidden_set} is still hidden: run `uv run shop eval hide --revert` first"
        )
    name = f"{hidden_set}.parquet"
    checksums = checked_files(repo_root, [name])
    templates = template_ids(repo_root)
    products = {str(row["product_id"]) for row in read_rows(repo_root, name)}
    unknown = products - templates.keys()
    if unknown:
        raise DetectionEvalError(f"{len(unknown)} hidden products are not in {ID_MAP_FILE}")
    published, already = select_products(env.call, {product: templates[product] for product in products})
    started = env.now()
    path = repo_root / "results" / f"hide-{hidden_set}-{started.strftime('%Y%m%dT%H%M%SZ')}" / RECORD_FILE
    record = HideRecord(
        hidden_set,
        published,
        already,
        utc_text(started),
        checksums=checksums,
        git=snapshot.git_sha(repo_root),
    )
    _save(path, record)
    set_published(env.call, published, published=False)
    wait_for_index(env.es, published, published=False)
    record.applied_at = utc_text(env.now())
    _save(path, record)
    return path


def revert(repo_root: Path, env: HideEnvironment) -> list[HideRecord]:
    """Publish again what the open records changed; running it twice, or after a restore, is harmless."""
    reverted = []
    for path, record in open_records(repo_root):
        record.reverting_at = record.reverting_at or utc_text(env.now())
        _save(path, record)
        set_published(env.call, record.template_ids, published=True)
        wait_for_index(env.es, record.template_ids, published=True)
        record.reverted_at = utc_text(env.now())
        _save(path, record)
        reverted.append(record)
    return reverted


def run_hide(repo_root: Path, hidden_set: str | None, env: HideEnvironment | None = None) -> int:
    """`--set <name> --apply` (a set) or `--revert` (None)."""
    try:
        env = env or _real_environment(repo_root)
        if hidden_set is None:
            done = revert(repo_root, env)
            for record in done:
                print(f"{record.hidden_set}: {len(record.template_ids)} products published again.")
            if not done:
                print("Nothing is hidden.")
            return 0
        path = apply_set(repo_root, hidden_set, env)
        record = HideRecord(**json.loads(path.read_text(encoding="utf-8")))
        print(
            f"{hidden_set}: {len(record.template_ids)} products hidden, in Odoo and in the search index "
            f"({len(record.already_unpublished)} were not published before).\n"
            f"Record: {path.relative_to(repo_root).as_posix()}. Put them back: `uv run shop eval "
            f"hide --revert`"
        )
        return 0
    except (
        DetectionEvalError,
        odoodb.SetupError,
        catalog_import.CatalogImportError,
        events.EventsError,
    ) as error:
        print(f"shop eval hide: {error}", file=sys.stderr)
        return 1
