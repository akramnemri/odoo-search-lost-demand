"""`uv run shop eval ndcg`: NDCG@10 of the shop's search engines on the dev queries (Task 3.4, protocol §6).

Modes (protocol §6.2):

- `http` — what a shopper sees: page 1 of the real `/shop?search=...` page (anonymous, read-only). The engine
  is chosen with the evaluation headers of Task 3.3 (`X-Lost-Demand-Key` = `LOAD_TEST_KEY` of `.env`,
  `X-Lost-Demand-Engine`); the response names the engine that answered (`X-Lost-Demand-Engine-Used`). If
  Elasticsearch failed and Odoo answered instead (`odoo_fallback`), the query is tried once more after a
  pause; a second fallback stops the run: mixing Odoo's results into an Elasticsearch row would corrupt it.
- `direct` — Elasticsearch only, as `shop_tools`, with **the module's own query code**
  (`addons/website_sale_lost_demand/services/query_builder.py`, loaded from its file: no copy that could
  drift),
  the same 1,000-hit cut and stock rule, cut to one shop page. Fast, for the tuning loop (Task 3.5). Odoo's
  filters are not applied: on the evaluation catalog every product is published, so both modes should agree;
  `both` measures it (the protocol's consistency check).
- `both` — `direct`, then `http`, and the consistency of the two per engine.

Each ranking keeps one shop page (`shop_ppg`, 21 products): NDCG@10 and judged@10 use the first 10, condensed
NDCG@10 the whole page. Products are mapped back to ESCI ids with `data/processed/odoo_id_map.parquet`.

The test sets (`test`, `test-typo`) are run once, after the freeze (Task 8.2, protocol §3 and §8):
`require_open` asks for the tag `m8-freeze`, the module as it was frozen, a clean commit, http mode and the
whole set, and refuses a second run. The run stops before the first query if one is missing; a run that fails
writes nothing.
`test-typo` also gives the drop from `test` (§6.3), so `test` runs first.
Inputs are checked against `data/processed/slice-manifest.json` before anything runs.

Outputs: `results/ndcg-<set>-<mode>-<UTC time>/` with `run.json` (docs/ai/04 §12), `rankings.jsonl` and
`scores.json` (git-ignored); the generated table `results/summary/ndcg-<set>-<mode>.md` (committed), written
only by a full run (no `--limit`).
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from shoptools import odoodb, snapshot, stack
from shoptools.data import slice_builder
from shoptools.data.typos import make_typo
from shoptools.doctor.system import RealSystem
from shoptools.envfile import parse_env
from shoptools.eval import breakdowns, metrics
from shoptools.eval.baseline_search import (
    ENGINE_HEADER,
    ENGINE_USED_HEADER,
    KEY_HEADER,
    BaselineError,
    parse_shop_page,
    read_id_map,
)

DEV = "dev"
DEV_TYPO = (
    "dev-typo"  # the dev queries with one seeded typo each, made at run time (Task 3.5, stream dev-typos)
)
TEST, TEST_TYPO = "test", "test-typo"
FINAL_SETS = (TEST, TEST_TYPO)  # run once, after the freeze
SETS = (DEV, DEV_TYPO, *FINAL_SETS)
ODOO = "odoo"
DEFAULT_ENGINES = (ODOO, "es_plain", "es_tuned")
ALL_ENGINES = (*DEFAULT_ENGINES, "es_tuned_stock")
# The protocol's corrected family (§6.5); other pairs would be descriptive only.
FAMILY = (("es_tuned", "es_plain"), ("es_tuned", ODOO), ("es_plain", ODOO))
HTTP, DIRECT, BOTH = "http", "direct", "both"
MODES = (HTTP, DIRECT, BOTH)

MODULE_SERVICES = Path("addons") / "website_sale_lost_demand" / "services"
QUERY_BUILDER = MODULE_SERVICES / "query_builder.py"
MODULE_CONFIG = MODULE_SERVICES / "config.py"
SYNONYMS = MODULE_SERVICES / "synonyms.py"
SUMMARY_DIR = Path("results") / "summary"
SLICE_MANIFEST = slice_builder.PROCESSED_DIR / "slice-manifest.json"
QUERY_FILES = {
    DEV: slice_builder.DEV_FILE,
    DEV_TYPO: slice_builder.DEV_FILE,
    TEST: slice_builder.TEST_FILE,
    TEST_TYPO: slice_builder.TYPO_FILE,
}
SCORES_FILE = "scores.json"  # in the run folder
MODULE_DIR = Path("addons") / "website_sale_lost_demand"
SLICE_CONFIG = Path("tools") / "shoptools" / "data" / "slice.toml"
PRODUCT_ALIAS = "shop-products"
TIMEOUT_SECONDS = 30
RETRY_PAUSE_SECONDS = 2.0
PROGRESS_EVERY = 50
_ODOO_IMAGE = re.compile(r"^\s*image:\s*(odoo-search-lost-demand/odoo:\S+)\s*$", re.MULTILINE)


class NdcgError(Exception):
    """The run cannot go on; the message says what to do."""


@dataclass(frozen=True)
class Ranking:
    products: list[str]  # ESCI product ids, best first (one shop page)
    engine_used: str
    fuzzy_term: str | None = None  # Odoo replaced the query by a similar word (engine odoo)
    took_ms: int | None = None  # Elasticsearch's own time (direct mode)


Fetch = Callable[[str, str], Ranking]  # (engine, query text) -> ranking


# --- inputs -------------------------------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class QuerySet:
    queries: list[tuple[int, str]]  # (query id, text as the shopper typed it), by query id
    judgments: dict[int, dict[str, float]]  # query id -> {ESCI product id: gain}
    checksums: dict[str, str]
    titles: dict[str, str] = field(default_factory=dict)  # Exact products of these queries -> title


def read_query_set(repo_root: Path, set_name: str = DEV, with_titles: bool = False) -> QuerySet:
    """The queries of a set and their judgments, after checking the files against the slice manifest and the
    stored gains against the protocol's. The typo sets have the judgments of the set they come from."""
    import pyarrow.parquet as pq

    processed = repo_root / slice_builder.PROCESSED_DIR
    try:
        manifest = json.loads((repo_root / SLICE_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise NdcgError(
            f"{SLICE_MANIFEST.as_posix()} unreadable ({error}): run `uv run shop data build-slice`"
        ) from error
    checksums: dict[str, str] = {}
    query_file = QUERY_FILES[set_name]
    judged_set = TEST if set_name in FINAL_SETS else DEV
    catalog_file = (slice_builder.CATALOG_FILE,) if with_titles else ()
    for name in (query_file, slice_builder.QRELS_FILE, *catalog_file):
        path = processed / name
        if not path.is_file():
            raise NdcgError(f"{path} is missing: run `uv run shop data build-slice`")
        checksums[name] = _sha256(path)
        expected = manifest.get("outputs", {}).get(name, {}).get("sha256")
        if checksums[name] != expected:
            raise NdcgError(f"{name} does not match {SLICE_MANIFEST.as_posix()}: rebuild the slice")
    queries = sorted(
        (int(row["query_id"]), str(row["query"])) for row in pq.read_table(processed / query_file).to_pylist()
    )
    judgments: dict[int, dict[str, float]] = {}
    for row in pq.read_table(processed / slice_builder.QRELS_FILE).to_pylist():
        if row["query_set"] != judged_set:
            continue  # a dev run never reads the test judgments (protocol §3)
        if metrics.GAINS.get(row["esci_label"]) != row["gain"]:
            raise NdcgError(f"qrels gain {row['gain']} for label {row['esci_label']} is not the protocol's")
        judgments.setdefault(int(row["query_id"]), {})[str(row["product_id"])] = float(row["gain"])
    if not with_titles:
        return QuerySet(queries, judgments, checksums)
    return QuerySet(queries, judgments, checksums, _exact_titles(processed, judgments))


def exact_products(judgments: Mapping[int, Mapping[str, float]]) -> dict[int, list[str]]:
    """Query id -> its Exact products (the highest gain)."""
    return {
        query_id: [product for product, gain in gains.items() if gain >= metrics.GAINS["E"]]
        for query_id, gains in judgments.items()
    }


def _exact_titles(processed: Path, judgments: Mapping[int, Mapping[str, float]]) -> dict[str, str]:
    import pyarrow.parquet as pq

    catalog = pq.read_table(processed / slice_builder.CATALOG_FILE, columns=["product_id", "product_title"])
    titles = {row["product_id"]: row["product_title"] or "" for row in catalog.to_pylist()}
    exact = {product for products in exact_products(judgments).values() for product in products}
    missing = exact - titles.keys()
    if missing:
        raise NdcgError(f"{len(missing)} Exact products are not in the catalog file: rebuild the slice")
    return {product: titles[product] for product in exact}


def require_open(
    repo_root: Path, set_name: str, mode: str, limit: int | None, compare_to: str | None
) -> None:
    """The conditions of a test-set run (protocol §3, §6.2 and §8); nothing to check for the dev sets."""
    from shoptools.eval import hidden

    if set_name not in FINAL_SETS:
        return
    if mode != HTTP or limit is not None or compare_to is not None:
        raise NdcgError(f"the {set_name} set is run whole, in http mode, without --limit or --compare-to")
    try:
        hidden.require_freeze(repo_root, f"the {set_name} set")
    except hidden.DetectionEvalError as error:
        raise NdcgError(str(error)) from error
    if module_changed(repo_root, hidden.FREEZE_TAG):
        raise NdcgError(f"the module changed since {hidden.FREEZE_TAG}: a change needs a new freeze")
    if snapshot.git_sha(repo_root).endswith("-dirty"):
        raise NdcgError("the working copy has changes: a reported run needs a clean commit (protocol §8)")
    if previous_runs(repo_root, set_name):
        raise NdcgError(f"the {set_name} set has already been run, and it is run once: see results/")
    if set_name == TEST_TYPO and not previous_runs(repo_root, TEST):
        raise NdcgError("run --set test first: test-typo reports the drop from it")


def module_changed(repo_root: Path, tag: str) -> bool:
    command = ["git", "-C", str(repo_root), "diff", "--quiet", tag, "--", MODULE_DIR.as_posix()]
    return subprocess.run(command, capture_output=True, check=False).returncode != 0


def previous_runs(repo_root: Path, set_name: str) -> list[Path]:
    """Run folders of a set in http mode (`ndcg-test-http-*` does not match `ndcg-test-typo-http-*`), or its
    committed table when the folders are on another computer."""
    folders = sorted((repo_root / "results").glob(f"ndcg-{set_name}-{HTTP}-*"))
    table = repo_root / SUMMARY_DIR / f"ndcg-{set_name}-{HTTP}.md"
    return folders or ([table] if table.is_file() else [])


def load_module_file(path: Path, name: str) -> ModuleType:
    """Import one of the module's pure service files by path (they use no relative imports)."""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise NdcgError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


def tuned_label(query_builder: ModuleType) -> str:
    """What `es_tuned` is in this code: the name of the configuration the shop uses, e.g. "`TUNED_V1`"."""
    names = [
        name
        for name, value in vars(query_builder).items()
        if name.startswith("TUNED_V") and value is query_builder.TUNED
    ]
    return f"`{names[0]}`" if names else "`TUNED` (unnamed)"


# --- fetching rankings --------------------------------------------------------------------------------------


def http_fetcher(key: str, esci_of: Mapping[int, str], base_url: str = stack.ODOO_URL) -> Fetch:
    def fetch(engine: str, query: str) -> Ranking:
        url = f"{base_url}/shop?{urllib.parse.urlencode({'search': query})}"
        request = urllib.request.Request(url, headers={KEY_HEADER: key, ENGINE_HEADER: engine})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                body = response.read().decode("utf-8", errors="replace")
                used = response.headers.get(ENGINE_USED_HEADER) or ""
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise NdcgError(
                f"the shop did not answer ({error}): is the stack up? `uv run shop status`"
            ) from error
        try:
            page = parse_shop_page(body)
        except BaselineError as error:
            raise NdcgError(str(error)) from error
        products = [
            esci_of.get(template_id, f"odoo-template-{template_id}") for template_id in page.template_ids
        ]
        return Ranking(products=products, engine_used=used, fuzzy_term=page.fuzzy_term)

    return fetch


RULES_SQL = (
    "SELECT COALESCE(json_agg(json_build_array(rule_type, terms, targets) ORDER BY id), '[]') "
    "FROM lost_demand_synonym WHERE active"
)


def read_rules(repo_root: Path) -> list[Any]:
    """The shop's active synonym rules, parsed by the module's own code: direct mode ranks as the shop does.
    Read-only, with psql in the `db` container like the doctor: no rights for the integration user."""
    from shoptools.doctor.system import RealSystem

    synonyms = load_module_file(repo_root / SYNONYMS, "lost_demand_synonyms")
    settings = odoodb.read_settings(repo_root / ".env")
    command = stack.compose_command(
        repo_root, "exec", "-T", "db", "psql", "-U", "odoo", "-d", settings.db_name, "-tAc", RULES_SQL
    )
    answer = RealSystem().run(command, timeout=30.0)
    if answer is None or not answer.ok:
        raise NdcgError("the synonym rules cannot be read from the shop database: `uv run shop doctor`")
    return [synonyms.parse_rule(*row) for row in json.loads(answer.stdout)]


def synonym_match(text: str, rules: Sequence[Any], query_builder: ModuleType, repo_root: Path) -> Any:
    if not rules:
        return None
    found = load_module_file(repo_root / SYNONYMS, "lost_demand_synonyms").match_rules(text, rules)
    return query_builder.SynonymMatch(*found) if found else None


EsPost = Callable[[str, Mapping[str, Any] | None], Mapping[str, Any]]  # (path, body or None for GET) -> JSON


def es_caller(password: str, base_url: str = stack.ELASTICSEARCH_URL) -> EsPost:
    """Read-only calls as `shop_tools` (role in docker/es-setup/setup.sh: read on shop-*)."""
    auth = "Basic " + base64.b64encode(f"shop_tools:{password}".encode()).decode()

    def call(path: str, body: Mapping[str, Any] | None) -> Mapping[str, Any]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            base_url + path,
            data=data,
            headers={"Content-Type": "application/json", "Authorization": auth},
            method="POST" if data is not None else "GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            raise NdcgError(f"Elasticsearch call {path} failed ({error}): `uv run shop doctor`") from error

    return call


def direct_fetcher(
    es: EsPost,
    query_builder: ModuleType,
    website_id: int,
    max_hits: int,
    depth: int,
    esci_of: Mapping[int, str],
    rules: Sequence[Any] = (),
    repo_root: Path = Path("."),
) -> Fetch:
    """The module's query, sent to Elasticsearch directly; the module's cut and stock rule, one page kept."""

    def fetch(engine: str, query: str) -> Ranking:
        if engine == ODOO:
            raise NdcgError("engine odoo exists only in http mode")
        text = query_builder.clean_query(query)
        if not text:
            return Ranking(products=[], engine_used=engine)
        filters = query_builder.SearchFilters(website_id=website_id)
        response = es(
            f"/{PRODUCT_ALIAS}/_search",
            query_builder.build_search(
                engine,
                text,
                filters,
                max_hits,
                synonyms=synonym_match(text, rules, query_builder, repo_root),
            ),
        )
        try:
            ids = query_builder.hit_ids(response, in_stock_first=query_builder.stock_first(engine))[:depth]
        except ValueError as error:  # MalformedResponse
            raise NdcgError(f"unexpected Elasticsearch answer: {error}") from error
        took = response.get("took")
        products = [esci_of.get(template_id, f"odoo-template-{template_id}") for template_id in ids]
        return Ranking(products=products, engine_used=engine, took_ms=took if isinstance(took, int) else None)

    return fetch


# --- the state of the shop, for run.json --------------------------------------------------------------------


@dataclass(frozen=True)
class ShopFacts:
    website_id: int
    page_size: int  # shop_ppg: products per page
    module_version: str
    published_products: int
    elasticsearch: str
    index: str  # the index behind the alias
    definition_version: int | None
    documents: int
    sold_out_documents: int


Call = Callable[[str, str, dict[str, Any]], Any]  # JSON-2 (model, method, body)


def read_shop_facts(call: Call, es: EsPost) -> ShopFacts:
    try:
        (website,) = call("website", "search_read", {"domain": [], "fields": ["id", "shop_ppg"], "limit": 1})
        (module,) = call(
            "ir.module.module",
            "search_read",
            {"domain": [["name", "=", "website_sale_lost_demand"]], "fields": ["installed_version"]},
        )
        published = call(
            "product.template",
            "search_count",
            {"domain": [["is_published", "=", True], ["sale_ok", "=", True]]},
        )
    except odoodb.SetupError as error:
        raise NdcgError(f"reading the shop over JSON-2 failed ({error}): `uv run shop doctor`") from error
    aliases = es(f"/_alias/{PRODUCT_ALIAS}", None)
    if len(aliases) != 1:
        raise NdcgError(f"alias {PRODUCT_ALIAS} must point to exactly one index: `uv run shop index rebuild`")
    (index,) = aliases
    mapping = es(f"/{index}/_mapping", None)
    meta = mapping.get(index, {}).get("mappings", {}).get("_meta", {})
    return ShopFacts(
        website_id=int(website["id"]),
        page_size=int(
            website.get("shop_ppg") or 21
        ),  # Odoo's own default (website_sale controllers/main.py:312)
        module_version=str(module.get("installed_version") or ""),
        published_products=int(published),
        elasticsearch=str(es("/", None).get("version", {}).get("number", "")),
        index=index,
        definition_version=meta.get("definition_version"),
        documents=int(es(f"/{PRODUCT_ALIAS}/_count", {"query": {"match_all": {}}})["count"]),
        sold_out_documents=int(
            es(f"/{PRODUCT_ALIAS}/_count", {"query": {"term": {"in_stock": False}}})["count"]
        ),
    )


# --- one run ------------------------------------------------------------------------------------------------


@dataclass
class ModeResult:
    mode: str
    rankings: dict[str, dict[int, Ranking]] = field(default_factory=dict)  # engine -> query id -> ranking
    retried: list[tuple[str, int]] = field(default_factory=list)  # (engine, query id) answered by the
    # fallback once, then by the engine: a missed 500 ms deadline worth looking at (Task 3.3)


def _modes(mode: str) -> tuple[str, ...]:
    return (DIRECT, HTTP) if mode == BOTH else (mode,)


def _engines_for(mode: str, engines: Sequence[str]) -> list[str]:
    return [engine for engine in engines if not (mode == DIRECT and engine == ODOO)]


def _fetch_checked(
    fetch: Fetch, engine: str, query: str, sleep: Callable[[float], None]
) -> tuple[Ranking, bool]:
    """The ranking of `engine`; one retry when another engine answered (Elasticsearch fallback)."""
    ranking = fetch(engine, query)
    if ranking.engine_used == engine:
        return ranking, False
    sleep(RETRY_PAUSE_SECONDS)
    ranking = fetch(engine, query)
    if ranking.engine_used != engine:
        answered = ranking.engine_used or "no engine header (is LOAD_TEST_KEY active in the odoo container?)"
        raise NdcgError(
            f"engine {engine} was not used for {query!r} twice (answered by {answered}): run stopped, "
            "nothing written. Check `uv run shop doctor`; after `uv run shop env init`, run "
            "`docker compose up -d odoo`"
        )
    return ranking, True


def collect(
    mode: str,
    fetch: Fetch,
    engines: Sequence[str],
    queries: Sequence[tuple[int, str]],
    write: Callable[[str], None],
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> ModeResult:
    result = ModeResult(mode=mode)
    active = _engines_for(mode, engines)
    for engine in active:  # warm-up, not counted: a cold cache must not cause a fallback (Task 3.3)
        _fetch_checked(fetch, engine, queries[0][1], sleep)
    total = len(queries) * len(active)
    done = 0
    started = clock()
    for engine in active:
        result.rankings[engine] = {}
        for query_id, text in queries:
            ranking, retried = _fetch_checked(fetch, engine, text, sleep)
            result.rankings[engine][query_id] = ranking
            if retried:
                result.retried.append((engine, query_id))
            done += 1
            if done % PROGRESS_EVERY == 0 or done == total:
                elapsed = clock() - started
                left = elapsed / done * (total - done)
                write(f"  {mode}: {done}/{total} rankings, {elapsed:.0f} s, about {left:.0f} s left\n")
    return result


@dataclass(frozen=True)
class EngineSummary:
    engine: str
    scored: int  # queries with an NDCG (excluded: no relevant judged product)
    excluded: int
    ndcg: metrics.Interval
    judged: float | None  # mean over queries with at least one result
    condensed: float
    no_result: int  # queries for which the engine showed nothing


def summarise(
    result: ModeResult, judgments: Mapping[int, Mapping[str, float]], seed: int
) -> tuple[dict[str, list[metrics.QueryScore]], list[EngineSummary], list[metrics.Comparison]]:
    scores: dict[str, list[metrics.QueryScore]] = {}
    summaries: list[EngineSummary] = []
    per_engine: dict[str, dict[int, float]] = {}
    for engine, rankings in result.rankings.items():
        scores[engine] = [
            metrics.score(query_id, ranking.products, judgments.get(query_id, {}))
            for query_id, ranking in sorted(rankings.items())
        ]
        valid = [item for item in scores[engine] if item.ndcg is not None]
        if not valid:
            raise NdcgError(f"no query of engine {engine} could be scored")
        per_engine[engine] = {item.query_id: item.ndcg for item in valid if item.ndcg is not None}
        judged_values = [item.judged for item in valid if item.judged is not None]
        rng = slice_builder.derived_rng(seed, f"ndcg-bootstrap:{engine}")
        summaries.append(
            EngineSummary(
                engine=engine,
                scored=len(valid),
                excluded=len(scores[engine]) - len(valid),
                ndcg=metrics.bootstrap_interval(list(per_engine[engine].values()), rng),
                judged=metrics.mean(judged_values) if judged_values else None,
                condensed=metrics.mean([item.condensed for item in valid if item.condensed is not None]),
                no_result=sum(1 for item in scores[engine] if item.results == 0),
            )
        )
    comparisons = [
        metrics.compare(
            first,
            second,
            per_engine[first],
            per_engine[second],
            slice_builder.derived_rng(seed, f"ndcg-difference:{first}-{second}"),
            slice_builder.derived_rng(seed, f"ndcg-permutation:{first}-{second}"),
        )
        for first, second in FAMILY
        if first in per_engine and second in per_engine
    ]
    adjusted = metrics.holm({f"{item.first}-{item.second}": item.p_value for item in comparisons})
    comparisons = [replace(item, p_holm=adjusted[f"{item.first}-{item.second}"]) for item in comparisons]
    return scores, summaries, comparisons


@dataclass(frozen=True)
class Consistency:
    engine: str
    queries: int
    same_top10: int  # queries whose top 10 is identical in both modes
    ndcg_direct: float
    ndcg_http: float


def consistency(
    direct: ModeResult, http: ModeResult, judgments: Mapping[int, Mapping[str, float]]
) -> list[Consistency]:
    rows = []
    for engine, direct_rankings in direct.rankings.items():
        http_rankings = http.rankings.get(engine)
        if http_rankings is None:
            continue
        shared = sorted(set(direct_rankings) & set(http_rankings))
        same = sum(
            1
            for query_id in shared
            if direct_rankings[query_id].products[: metrics.CUTOFF]
            == http_rankings[query_id].products[: metrics.CUTOFF]
        )

        def mean_ndcg(rankings: Mapping[int, Ranking], queries: Sequence[int] = tuple(shared)) -> float:
            values = [metrics.ndcg(rankings[query].products, judgments.get(query, {})) for query in queries]
            return metrics.mean([value for value in values if value is not None])

        rows.append(
            Consistency(engine, len(shared), same, mean_ndcg(direct_rankings), mean_ndcg(http_rankings))
        )
    return rows


# --- writing ------------------------------------------------------------------------------------------------


def _write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, target)


def _interval(interval: metrics.Interval) -> str:
    return f"{interval.mean:.4f} [{interval.low:.4f}, {interval.high:.4f}]"


def _signed(interval: metrics.Interval) -> str:
    return f"{interval.mean:+.4f} [{interval.low:+.4f}, {interval.high:+.4f}]"


@dataclass(frozen=True)
class SubsetScore:
    subset: str
    engine: str
    ndcg: metrics.Interval
    queries: int


def break_down(
    query_set: QuerySet, scores: Mapping[str, Sequence[metrics.QueryScore]], seed: int
) -> list[SubsetScore]:
    """NDCG@10 per engine on the subsets of protocol §6.4 (descriptive: intervals, no test)."""
    members = breakdowns.subsets(query_set.queries, exact_products(query_set.judgments), query_set.titles)
    rows = []
    for subset, ids in members.items():
        for engine, items in scores.items():
            values = [item.ndcg for item in items if item.query_id in ids and item.ndcg is not None]
            if values:
                rng = slice_builder.derived_rng(seed, f"ndcg-breakdown:{subset}:{engine}")
                rows.append(SubsetScore(subset, engine, metrics.bootstrap_interval(values, rng), len(values)))
    return rows


def render_breakdown(mode: str, rows: Sequence[SubsetScore]) -> str:
    if not rows:
        return ""
    engines = list(dict.fromkeys(row.engine for row in rows))
    lines = [
        f"## Breakdown (protocol §6.4), mode `{mode}`: NDCG@10 [95 % CI]",
        "",
        "| Subset | Queries | " + " | ".join(f"`{engine}`" for engine in engines) + " |",
        "|---|---|" + "---|" * len(engines),
    ]
    for subset in dict.fromkeys(row.subset for row in rows):
        cells = {row.engine: row for row in rows if row.subset == subset}
        count = next(iter(cells.values())).queries
        note = " (indicative)" if count < breakdowns.INDICATIVE_BELOW else ""
        lines.append(
            f"| {subset} | {count}{note} | " + " | ".join(_interval(cells[e].ndcg) for e in engines) + " |"
        )
    lines += ["", "Descriptive only: no test is made on the subsets.", ""]
    return "\n".join(lines)


def typo_drop(
    repo_root: Path, scores: Mapping[str, Sequence[metrics.QueryScore]], seed: int
) -> tuple[str, dict[str, metrics.Interval]]:
    """Per engine, mean of (test-typo − test) over the queries, paired (protocol §6.3)."""
    folder = previous_runs(repo_root, TEST)[-1]
    try:
        before = json.loads((folder / SCORES_FILE).read_text(encoding="utf-8"))[HTTP]
    except (OSError, ValueError, KeyError) as error:
        raise NdcgError(f"scores of the test run unreadable in {folder} ({error})") from error
    drops = {}
    for engine, items in scores.items():
        then = {row["query_id"]: row["ndcg"] for row in before.get(engine, []) if row["ndcg"] is not None}
        differences = [
            item.ndcg - then[item.query_id]
            for item in items
            if item.ndcg is not None and item.query_id in then
        ]
        if differences:
            rng = slice_builder.derived_rng(seed, f"ndcg-typo-drop:{engine}")
            drops[engine] = metrics.bootstrap_interval(differences, rng)
    return folder.name, drops


def unchanged_typos(repo_root: Path) -> int:
    import pyarrow.parquet as pq

    rows = pq.read_table(repo_root / slice_builder.PROCESSED_DIR / slice_builder.TYPO_FILE).to_pylist()
    return sum(1 for row in rows if row["query"] == row["query_original"])


def render_drop(run_id: str, drops: Mapping[str, metrics.Interval], unchanged: int) -> str:
    lines = [
        f"## Drop from the test queries (run `{run_id}`)",
        "",
        f"{unchanged} queries have no word of 4 letters or more and are unchanged.",
        "",
        "| Engine | Mean difference, with typo − without [95 % CI] |",
        "|---|---|",
    ]
    lines += [f"| `{engine}` | {_signed(interval)} |" for engine, interval in drops.items()]
    return "\n".join(lines) + "\n"


def render_summary(
    meta: Mapping[str, Any],
    sections: Sequence[tuple[str, list[EngineSummary], list[metrics.Comparison]]],
    agreement: Sequence[Consistency],
) -> str:
    git = str(meta["git_sha"])
    short = git[:7] + ("-dirty" if meta["git_dirty"] else "")
    lines = [
        f"# NDCG@10 on the {meta['config']['set']} queries — mode {meta['config']['mode']}",
        "",
        "Generated by `uv run shop eval ndcg` (tools/shoptools/eval/ndcg.py); do not edit by hand.",
        f"Run `{meta['run_id']}` at commit `{short}`, {meta['started_at']}, {meta['seconds']} s. "
        + (
            "**Test set, run once after the freeze (Task 8.2): the reported result.**"
            if meta["config"]["set"] in FINAL_SETS
            else "**Dev queries only: a tuning baseline, not a reported result** (the test set is run once, "
            "Task 8.2)."
        ),
        "",
        f"- Queries: {meta['queries']} {meta['config']['set']} queries; gains E 1.0, S 0.1, C 0.01, I 0; "
        f"one shop page ({meta['shop']['page_size']} products) per query; 95 % percentile bootstrap "
        f"intervals ({metrics.RESAMPLES:,} resamples), paired randomization tests "
        f"({metrics.PERMUTATIONS:,} permutations), "
        f"seed {meta['seed']}.",
        f"- Engines: `es_tuned` is {meta['config']['tuned']}, with {len(meta['synonym_rules'])} "
        "active synonym rules; `query_builder.py` "
        f"SHA-256 `{meta['config']['query_builder_sha256'][:12]}…`. Index `{meta['shop']['index']}` "
        f"(definition {meta['shop']['definition_version']}), {meta['shop']['documents']:,} documents, "
        f"{meta['shop']['sold_out_documents']:,} sold out; module {meta['shop']['module_version']}.",
        f"- Catalog: {meta['shop']['published_products']:,} published products (all judged for some query: "
        "few unrelated products, protocol §10).",
        "",
    ]
    for mode, summaries, comparisons in sections:
        lines += [
            f"## Mode `{mode}`",
            "",
            "| Engine | Queries scored | NDCG@10 [95 % CI] | judged@10 | condensed NDCG@10 "
            "| queries with no result |",
            "|---|---|---|---|---|---|",
        ]
        for item in summaries:
            judged = f"{item.judged:.3f}" if item.judged is not None else "—"
            lines.append(
                f"| `{item.engine}` | {item.scored} (+{item.excluded} excluded) | {_interval(item.ndcg)} | "
                f"{judged} | {item.condensed:.4f} | {item.no_result} |"
            )
        if comparisons:
            lines += [
                "",
                "| Comparison | Queries | Mean difference [95 % CI] | p (randomization) | p (Holm) |",
                "|---|---|---|---|---|",
            ]
            for item in comparisons:
                holm = f"{item.p_holm:.4f}" if item.p_holm is not None else "—"
                lines.append(
                    f"| `{item.first}` − `{item.second}` | {item.queries} | {_signed(item.difference)} | "
                    f"{item.p_value:.4f} | {holm} |"
                )
        lines.append("")
    if agreement:
        lines += [
            "## Consistency of the two modes (protocol §6.2)",
            "",
            "| Engine | Queries | Same top 10 in both modes | NDCG@10 direct | NDCG@10 http |",
            "|---|---|---|---|---|",
        ]
        for row in agreement:
            lines.append(
                f"| `{row.engine}` | {row.queries} | {row.same_top10} ({row.same_top10 / row.queries:.1%}) | "
                f"{row.ndcg_direct:.4f} | {row.ndcg_http:.4f} |"
            )
        lines.append("")
    if meta.get("fallback_retries"):
        retried = ", ".join(f"{engine} query {query_id}" for engine, query_id in meta["fallback_retried"])
        lines.append(
            f"Fallback retries in http mode: {meta['fallback_retries']} ({retried}), each answered by the "
            "engine on the retry; the scores use the retry's ranking."
        )
        lines.append("")
    return "\n".join(lines)


def dev_typo_queries(
    queries: Sequence[tuple[int, str]], seed: int, min_letters: int
) -> list[tuple[int, str]]:
    """The dev queries with one seeded typo each (protocol §6.3 model; unchanged without a long word)."""
    rng = slice_builder.derived_rng(seed, "dev-typos")
    typed = []
    for query_id, text in queries:
        typo = make_typo(text, rng, min_letters)
        typed.append((query_id, typo.text if typo is not None else text))
    return typed


@dataclass(frozen=True)
class RunComparison:
    mode: str
    engine: str
    queries: int
    changed_top10: int  # queries whose top 10 differs between the two runs
    difference: metrics.Interval  # this run − the other run, per query
    p_value: float


def compare_runs(
    repo_root: Path,
    other_run: str,
    set_name: str,
    scores: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]],
    results: Sequence[ModeResult],
    seed: int,
) -> list[RunComparison]:
    """Paired comparison with an earlier run on the same queries (Task 3.6: before and after a change of the
    Elasticsearch state, such as synonyms, which the tuning harness cannot vary within one run)."""
    folder = repo_root / "results" / other_run
    try:
        other_meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        other_scores = json.loads((folder / SCORES_FILE).read_text(encoding="utf-8"))
        other_lines = (folder / "rankings.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError) as error:
        raise NdcgError(f"cannot read run {other_run} ({error}): give a folder name of results/") from error
    if other_meta.get("config", {}).get("set") != set_name:
        raise NdcgError(f"run {other_run} used another query set; compare runs of the --set {set_name}")
    other_rankings: dict[tuple[str, str, int], list[str]] = {}
    for line in other_lines:
        row = json.loads(line)
        other_rankings[(row["mode"], row["engine"], row["query_id"])] = row["products"][: metrics.CUTOFF]
    rows = []
    for result in results:
        for engine, current in scores.get(result.mode, {}).items():
            before = other_scores.get(result.mode, {}).get(engine)
            if before is None:
                continue
            now = {item["query_id"]: item["ndcg"] for item in current if item["ndcg"] is not None}
            then = {item["query_id"]: item["ndcg"] for item in before if item["ndcg"] is not None}
            label = f"ndcg-compare:{result.mode}:{engine}"
            comparison = metrics.compare(
                "this",
                "other",
                now,
                then,
                slice_builder.derived_rng(seed, label + ":difference"),
                slice_builder.derived_rng(seed, label + ":permutation"),
            )
            changed = sum(
                1
                for query_id, ranking in result.rankings.get(engine, {}).items()
                if ranking.products[: metrics.CUTOFF] != other_rankings.get((result.mode, engine, query_id))
            )
            rows.append(
                RunComparison(
                    result.mode,
                    engine,
                    comparison.queries,
                    changed,
                    comparison.difference,
                    comparison.p_value,
                )
            )
    return rows


def render_comparison(other_run: str | None, rows: Sequence[RunComparison]) -> str:
    if not other_run:
        return ""
    lines = [
        f"## Compared with run `{other_run}` (this run − that run, same queries)",
        "",
        "| Mode | Engine | Queries | Top 10 changed | Mean difference [95 % CI] | p (randomization) |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row.mode} | `{row.engine}` | {row.queries} | {row.changed_top10} | "
            f"{_signed(row.difference)} | {row.p_value:.4f} |"
        )
    return "\n".join(lines) + "\n"


def _command(
    set_name: str, engines: Sequence[str], mode: str, limit: int | None, compare_to: str | None = None
) -> str:
    parts = ["uv run shop eval ndcg", f"--set {set_name}", f"--engine {','.join(engines)}", f"--mode {mode}"]
    if limit is not None:
        parts.append(f"--limit {limit}")
    if compare_to:
        parts.append(f"--compare-to {compare_to}")
    return " ".join(parts)


def _machine(repo_root: Path) -> dict[str, Any]:
    system = RealSystem()
    ram = system.ram_bytes()
    env_path = repo_root / ".env"
    profile = (
        parse_env(env_path.read_text(encoding="utf-8")).get("RAM_PROFILE", "") if env_path.is_file() else ""
    )
    return {
        "os": system.os_description(),
        "cpu_count": os.cpu_count(),
        "ram_gb": round(ram / 1e9, 1) if ram else None,
        "profile": profile,
        "python": platform.python_version(),
    }


def _odoo_image(repo_root: Path) -> str:
    match = _ODOO_IMAGE.search((repo_root / stack.COMPOSE_FILE).read_text(encoding="utf-8"))
    return match.group(1) if match else ""


@dataclass
class Connections:
    """What a run talks to; tests replace it with fakes."""

    fetchers: dict[str, Fetch]
    facts: ShopFacts
    rules: Sequence[Any] = ()  # active synonym rules


def connect(
    repo_root: Path, modes: Sequence[str], esci_of: Mapping[int, str], query_builder: ModuleType
) -> Connections:
    from shoptools.catalog_import import CatalogImportError, json2_caller

    env_path = repo_root / ".env"
    if not env_path.is_file():
        raise NdcgError(".env is missing: run `uv run shop env init`")
    env = parse_env(env_path.read_text(encoding="utf-8"))
    password = env.get("SHOP_TOOLS_ES_PASSWORD", "")
    if not password:
        raise NdcgError(".env has no SHOP_TOOLS_ES_PASSWORD: run `uv run shop env init`")
    es = es_caller(password)
    try:
        facts = read_shop_facts(json2_caller(repo_root), es)
    except CatalogImportError as error:
        raise NdcgError(str(error)) from error
    rules = read_rules(repo_root)
    fetchers: dict[str, Fetch] = {}
    if HTTP in modes:
        key = env.get("LOAD_TEST_KEY", "")
        if not key:
            raise NdcgError(
                ".env has no LOAD_TEST_KEY: run `uv run shop env init`, then `docker compose up -d odoo`"
            )
        fetchers[HTTP] = http_fetcher(key, esci_of)
    if DIRECT in modes:
        config = load_module_file(repo_root / MODULE_CONFIG, "lost_demand_module_config")
        max_hits = int(
            config.OPTIONAL_NUMBERS["SEARCH_MAX_HITS"][0]
        )  # the module's default (not overridden in compose)
        fetchers[DIRECT] = direct_fetcher(
            es, query_builder, facts.website_id, max_hits, facts.page_size, esci_of, rules, repo_root
        )
    return Connections(fetchers=fetchers, facts=facts, rules=rules)


def _print(text: str) -> None:
    # Flushed at once: a run takes minutes, and its progress must show in a log file, not only at the end.
    # Redirected to a file on Windows, stdout is cp1252: a character it lacks ("Δ") is replaced, never fatal
    # (Task 3.5: eleven runs crashed on their last line, after their results were written).
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    sys.stdout.write(text.encode(encoding, errors="replace").decode(encoding))
    sys.stdout.flush()


def run_ndcg(
    repo_root: Path,
    set_name: str = DEV,
    engines: Sequence[str] = DEFAULT_ENGINES,
    mode: str = HTTP,
    limit: int | None = None,
    write: Callable[[str], None] | None = None,
    connections: Connections | None = None,
    sleep: Callable[[float], None] = time.sleep,
    compare_to: str | None = None,
) -> int:
    write = write or _print
    try:
        return _run(repo_root, set_name, engines, mode, limit, write, connections, sleep, compare_to)
    except NdcgError as error:
        print(f"shop eval ndcg: {error}", file=sys.stderr)
        return 1


def _run(
    repo_root: Path,
    set_name: str,
    engines: Sequence[str],
    mode: str,
    limit: int | None,
    write: Callable[[str], None],
    connections: Connections | None,
    sleep: Callable[[float], None],
    compare_to: str | None = None,
) -> int:
    if set_name not in SETS:
        raise NdcgError(f"unknown set {set_name!r}: use --set {' or --set '.join(SETS)}")
    unknown = [engine for engine in engines if engine not in ALL_ENGINES]
    if unknown or not engines:
        raise NdcgError(f"unknown engine(s) {unknown}: choose from {', '.join(ALL_ENGINES)} or all")
    if mode not in MODES:
        raise NdcgError(f"unknown mode {mode!r}: choose from {', '.join(MODES)}")
    if mode == DIRECT and not _engines_for(DIRECT, engines):
        raise NdcgError(
            "engine odoo exists only in http mode: use --mode http or add an Elasticsearch engine"
        )
    if limit is not None and limit < 1:
        raise NdcgError("--limit must be at least 1")
    require_open(repo_root, set_name, mode, limit, compare_to)

    started_at = datetime.now(UTC)
    started = time.monotonic()
    try:
        slice_config = slice_builder.load_config(repo_root / SLICE_CONFIG)
    except slice_builder.SliceError as error:
        raise NdcgError(str(error)) from error
    if slice_config.gains != dict(metrics.GAINS):
        raise NdcgError(
            f"[gains] of {SLICE_CONFIG.as_posix()} differ from the protocol's {dict(metrics.GAINS)}"
        )
    seed = slice_config.seed
    query_set = read_query_set(repo_root, set_name, with_titles=set_name in (DEV, TEST))
    queries = query_set.queries
    if set_name == DEV_TYPO:
        queries = dev_typo_queries(queries, seed, slice_config.min_word_letters)
    queries = queries[:limit] if limit else queries
    try:
        esci_of = read_id_map(repo_root)
    except BaselineError as error:
        raise NdcgError(str(error)) from error
    query_builder = load_module_file(repo_root / QUERY_BUILDER, "lost_demand_query_builder")
    connections = connections or connect(repo_root, _modes(mode), esci_of, query_builder)

    write(f"NDCG@10, {set_name} set: {len(queries)} queries, engines {', '.join(engines)}, mode {mode}\n")
    results = []
    for current in _modes(mode):
        results.append(collect(current, connections.fetchers[current], engines, queries, write, sleep))

    sections = []
    extra = ""  # breakdown (dev, test) or drop from test (test-typo), of the last mode: http when it runs
    all_scores: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for result in results:
        scores, summaries, comparisons = summarise(result, query_set.judgments, seed)
        sections.append((result.mode, summaries, comparisons))
        if set_name in (DEV, TEST) and limit is None:
            extra = render_breakdown(result.mode, break_down(query_set, scores, seed))
        elif set_name == TEST_TYPO:
            run, drops = typo_drop(repo_root, scores, seed)
            extra = render_drop(run, drops, unchanged_typos(repo_root))
        all_scores[result.mode] = {
            engine: [asdict(item) for item in items] for engine, items in scores.items()
        }
    agreement = consistency(results[0], results[1], query_set.judgments) if mode == BOTH else []
    compared = compare_runs(repo_root, compare_to, set_name, all_scores, results, seed) if compare_to else []

    seconds = time.monotonic() - started
    git = snapshot.git_sha(repo_root)
    run_id = f"ndcg-{set_name}-{mode}-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    meta = {
        "run_id": run_id,
        "kind": "ndcg",
        "git_sha": git.removesuffix("-dirty"),
        "git_dirty": git.endswith("-dirty"),
        "command": _command(set_name, engines, mode, limit, compare_to),
        "config": {
            "set": set_name,
            "engines": list(engines),
            "mode": mode,
            "cutoff": metrics.CUTOFF,
            "gains": dict(metrics.GAINS),
            "resamples": metrics.RESAMPLES,
            "permutations": metrics.PERMUTATIONS,
            "query_builder_sha256": _sha256(repo_root / QUERY_BUILDER),
            "tuned": tuned_label(
                load_module_file(repo_root / QUERY_BUILDER, "lost_demand_query_builder_label")
            ),
            "limit": limit,
        },
        "seed": seed,
        "versions": {
            "odoo_image": _odoo_image(repo_root),
            "module": connections.facts.module_version,
            "elasticsearch": connections.facts.elasticsearch,
            "python": platform.python_version(),
        },
        "data": {
            **query_set.checksums,
            "odoo_id_map.parquet": _sha256(repo_root / slice_builder.PROCESSED_DIR / "odoo_id_map.parquet"),
        },
        "shop": asdict(connections.facts),
        "machine": _machine(repo_root),
        "queries": len(queries),
        "fallback_retries": sum(len(result.retried) for result in results),
        "fallback_retried": [list(item) for result in results for item in result.retried],
        "synonym_rules": [rule.line() for rule in connections.rules],
        "compared_to": compare_to,
        "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ended_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seconds": round(seconds, 1),
    }
    folder = repo_root / "results" / run_id
    rankings = [
        json.dumps(
            {"mode": result.mode, "engine": engine, "query_id": query_id, **asdict(ranking)},
            ensure_ascii=False,
        )
        for result in results
        for engine, by_query in result.rankings.items()
        for query_id, ranking in sorted(by_query.items())
    ]
    _write_text(folder / "rankings.jsonl", "\n".join(rankings) + "\n")
    _write_text(folder / SCORES_FILE, json.dumps(all_scores, indent=1) + "\n")
    _write_text(folder / "run.json", json.dumps(meta, indent=2) + "\n")
    parts = [render_summary(meta, sections, agreement), extra, render_comparison(compare_to, compared)]
    summary = "\n".join(part for part in parts if part)
    for title, summaries, comparisons in sections:
        write(f"{title}: " + "; ".join(f"{item.engine} {_interval(item.ndcg)}" for item in summaries) + "\n")
        for item in comparisons:
            write(f"  {item.first} - {item.second}: {_signed(item.difference)}, p Holm {item.p_holm:.4f}\n")
    for row in compared:
        write(
            f"  vs {compare_to}: {row.mode} {row.engine} {_signed(row.difference)}, p {row.p_value:.4f}, "
            f"{row.changed_top10} of {row.queries} top 10s changed\n"
        )
    if limit is not None:  # a quick look must not replace the committed table
        write(f"Done in {seconds:.0f} s. Run folder: results/{run_id}/ (table unchanged: --limit)\n")
        return 0
    table = SUMMARY_DIR / f"ndcg-{set_name}-{mode}.md"
    _write_text(repo_root / table, summary)
    write(f"Done in {seconds:.0f} s. Table: {table.as_posix()}; run folder: results/{run_id}/\n")
    return 0
