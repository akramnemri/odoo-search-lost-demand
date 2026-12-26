"""Entry point of `uv run shop <command>`.

Every command of the roadmap is declared here so `shop --help` shows the whole tool from day one.
Commands not built yet exit with code 1 and name the task that will implement them.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from shoptools import (
    __version__,
    catalog_import,
    events,
    index_rebuild,
    kibana,
    moduletest,
    odoodb,
    odoosrc,
    pg_watch,
    probe,
    probe_events,
    replay,
    scenario,
    shoppers_run,
    snapshot,
    stack,
)
from shoptools.data import esci, rees46, rees46_reader, slice_builder
from shoptools.doctor.expected import VERSIONS_FILE, find_repo_root, load_expected
from shoptools.doctor.report import SECTIONS, run_doctor
from shoptools.envfile import PROFILES, init_env
from shoptools.eval import (
    baseline_search,
    dashboards,
    detection,
    detection_spread,
    figures,
    hidden,
    misses,
    ndcg,
    speed,
    tuning,
)

ACTION_METAVAR = "<action>"

# command -> (help text, roadmap task that implements it; see docs/ai/05_ROADMAP.md)
PLANNED_COMMANDS: dict[str, tuple[str, str]] = {
    "doctor": ("check the machine, tools, stack and data", "0.5"),
    "lint": ("run the pre-commit quality gate", "0.6"),
    "env": ("generate .env secrets from .env.example", "1.1a"),
    "up": ("start the Docker Compose stack", "1.1b"),
    "down": ("stop the stack (never removes volumes)", "1.1b"),
    "status": ("show the state of the stack", "1.1b"),
    "logs": ("show logs of a stack service", "1.1b"),
    "db": ("create or reset the Odoo database", "1.2a"),
    "snapshot": ("save, restore or list database snapshots", "1.2b"),
    "test": ("run the tools or module test suites", "1.3"),
    "odoo-src": ("copy the Odoo source from the pinned image into .odoo-src/", "1.4a"),
    "data": ("fetch datasets and build the catalog slice", "2.1"),
    "import": ("import the catalog into Odoo", "2.4"),
    "index": ("rebuild or check the product index", "3.1"),
    "probe": ("measure freshness of product changes and shop events", "3.2"),
    "eval": ("run evaluation campaigns (baseline search, NDCG; later detection, speed)", "2.5"),
    "events": ("send a sample event to the event stream", "4.1"),
    "kibana": ("build and import Kibana dashboards and data views", "4.1"),
    "shoppers": ("run Locust virtual shoppers; watch the database during a run", "5.3"),
    "scenario": ("run scripted end-to-end scenarios", "6.4"),
    "replay": ("replay REES46 events into Elasticsearch", "7.3"),
}


def _add_doctor_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--section",
        action="append",
        choices=SECTIONS,
        help="check only this section (repeatable); default: all",
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="show expected values and hints for every line"
    )
    parser.add_argument(
        "--fix", action="store_true", help="offer safe repository-level fixes, asking before each one"
    )


def _run_doctor(namespace: argparse.Namespace) -> int:
    return run_doctor(namespace.section, as_json=namespace.json, verbose=namespace.verbose, fix=namespace.fix)


def _add_no_arguments(parser: argparse.ArgumentParser) -> None:
    pass


def _run_lint(namespace: argparse.Namespace) -> int:
    # Same command as the CI `lint` job, run with this environment's pre-commit (pinned in uv.lock).
    return subprocess.run([sys.executable, "-m", "pre_commit", "run", "--all-files"], check=False).returncode


def _add_env_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="env_action", metavar=ACTION_METAVAR, required=True)
    init = actions.add_parser("init", help="create .env, or add missing keys; existing values are kept")
    init.add_argument(
        "--profile",
        choices=sorted(PROFILES),
        help="(re)apply the memory settings of a RAM profile (default for a new .env: standard)",
    )


def _repo_root(command: str) -> Path | None:
    repo_root = find_repo_root(Path.cwd())
    if repo_root is None:
        print(f"shop {command}: run this command inside the repository.", file=sys.stderr)
    return repo_root


def _run_env(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("env")
    if repo_root is None:
        return 1
    result = init_env(repo_root / ".env.example", repo_root / ".env", namespace.profile)

    print(f"{'Created' if result.created else 'Updated'} {repo_root / '.env'}")
    if result.generated:
        print(f"  generated secrets: {', '.join(result.generated)}")
    if result.added:
        print(f"  added keys: {', '.join(result.added)}")
    if result.kept:
        print(f"  kept {len(result.kept)} existing values")
    if result.profile_applied:
        print(f"  applied RAM profile: {result.profile_applied}")
    print("Values are not shown. Read them in .env (git-ignored, never commit it).")
    return 0


def _add_up_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-kibana",
        action="store_true",
        help="start everything except Kibana (saves memory on 8 GB machines)",
    )


def _run_up(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("up")
    if repo_root is None:
        return 1
    images = load_expected(repo_root / VERSIONS_FILE).stack_images
    return stack.run_up(repo_root, images, no_kibana=namespace.no_kibana)


def _run_down(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("down")
    return 1 if repo_root is None else stack.run_down(repo_root)


def _run_status(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("status")
    return 1 if repo_root is None else stack.run_status(repo_root)


def _add_logs_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("service", nargs="?", choices=stack.SERVICES, help="one service; default: all")
    parser.add_argument(
        "--follow", "-f", action="store_true", help="keep printing new lines (Ctrl+C to stop)"
    )
    parser.add_argument(
        "--tail", type=int, default=200, help="lines per service to show first (default: 200)"
    )


def _run_logs(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("logs")
    if repo_root is None:
        return 1
    return stack.run_logs(repo_root, namespace.service, follow=namespace.follow, tail=namespace.tail)


def _add_db_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="db_action", metavar=ACTION_METAVAR, required=True)
    actions.add_parser("create", help="create the shop database (refuses if it exists)")
    actions.add_parser(
        "reset", help="DESTRUCTIVE: drop the database and its filestore, then create it (asks first)"
    )


def _run_db(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("db")
    if repo_root is None:
        return 1
    if namespace.db_action == "reset":
        return odoodb.run_reset(repo_root)
    return odoodb.run_create(repo_root)


def _add_snapshot_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="snapshot_action", metavar=ACTION_METAVAR, required=True)
    save = actions.add_parser("save", help="dump the database and its filestore to local/snapshots/<name>/")
    save.add_argument("name", help="snapshot name: lowercase letters, digits, '.', '_' and '-'")
    save.add_argument("--force", action="store_true", help="replace an existing snapshot of that name")
    restore = actions.add_parser(
        "restore", help="DESTRUCTIVE: replace the database and its filestore with a snapshot (asks first)"
    )
    restore.add_argument("name", help="snapshot name (see `shop snapshot list`)")
    actions.add_parser("list", help="list the saved snapshots")


def _run_snapshot(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("snapshot")
    if repo_root is None:
        return 1
    if namespace.snapshot_action == "save":
        return snapshot.run_save(repo_root, namespace.name, force=namespace.force)
    if namespace.snapshot_action == "restore":
        return snapshot.run_restore(repo_root, namespace.name)
    snapshot.run_list(repo_root)
    return 0


def _add_test_arguments(parser: argparse.ArgumentParser) -> None:
    suites = parser.add_subparsers(dest="test_suite", metavar="<suite>", required=True)
    # Any further arguments of `shop test tools` go to pytest (see main()).
    suites.add_parser(
        "tools", help="pytest on the host: tools/ and the module's pure services/ (+ pytest args)"
    )
    module = suites.add_parser(
        "module",
        help=f"Odoo tests of the module in the container, on a throwaway {moduletest.TEST_DB!r} database",
    )
    module.add_argument("--es", action="store_true", help="also run the tests that need Elasticsearch")
    module.add_argument(
        "--keep-db", action="store_true", help=f"keep {moduletest.TEST_DB!r} after the run, to inspect it"
    )
    suites.add_parser(
        "events", help="the event rules on the running Elasticsearch, in throwaway streams (+ pytest args)"
    )


def _run_test(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("test")
    if repo_root is None:
        return 1
    if namespace.test_suite == "tools":
        return moduletest.run_tool_tests(repo_root, namespace.extra_args)
    if namespace.test_suite == "events":
        return moduletest.run_tool_tests(repo_root, [*moduletest.EVENT_TESTS, *namespace.extra_args])
    return moduletest.run_module_tests(repo_root, with_es=namespace.es, keep_db=namespace.keep_db)


def _add_data_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="data_action", metavar=ACTION_METAVAR, required=True)
    fetch = actions.add_parser(
        "fetch", help="download a dataset into data/raw/ with checksums and provenance (asks first)"
    )
    fetch.add_argument("dataset", choices=["esci", "rees46"], help="esci (Task 2.1) or rees46 (Task 7.1)")
    fetch.add_argument(
        "--dry-run", action="store_true", help="show files, sizes, disk and time; download nothing"
    )
    fetch.add_argument("--yes", action="store_true", help="do not ask before downloading")
    fetch.add_argument(
        "--months", help="rees46 only: comma-separated months, e.g. oct or oct,nov (default: the pin's, oct)"
    )
    profile = actions.add_parser(
        "profile", help="write aggregate statistics of a fetched dataset to results/summary/"
    )
    profile.add_argument("dataset", choices=["esci", "rees46"])
    profile.add_argument("--months", help="rees46 only: comma-separated months (default: the pin's, oct)")
    preview = actions.add_parser(
        "preview", help="print REES46 rows mapped to canonical events (04 §7); sends nothing (Task 7.2)"
    )
    preview.add_argument("dataset", choices=["rees46"])
    preview.add_argument("--months", help="comma-separated months (default: the pin's, oct)")
    preview.add_argument("--from", dest="start", help="first time, UTC: 2019-10-01 or 2019-10-01T12:00")
    preview.add_argument("--to", dest="end", help="end, UTC, excluded; a bare date means the end of that day")
    preview.add_argument(
        "--limit", type=int, default=3, help=f"events to print (1-{rees46_reader.PREVIEW_MAX}, default 3)"
    )
    preview.add_argument(
        "--count", action="store_true", help="print nothing per event: count the range and time the reading"
    )
    build = actions.add_parser(
        "build-slice",
        help="build the query sets, qrels and catalog in data/processed/ from ESCI (seeded, reproducible)",
    )
    build.add_argument(
        "--dry-run", action="store_true", help="check inputs and select the queries; write nothing"
    )


def _run_data(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("data")
    if repo_root is None:
        return 1
    if namespace.data_action == "build-slice":
        return slice_builder.run_build_slice(repo_root, dry_run=namespace.dry_run)
    if namespace.data_action == "preview":
        return rees46_reader.run_preview(
            repo_root,
            rees46.parse_months(namespace.months),
            namespace.start,
            namespace.end,
            limit=namespace.limit,
            count=namespace.count,
        )
    if namespace.dataset == "esci" and namespace.months:
        print("shop data: --months is for rees46 only", file=sys.stderr)
        return 2
    if namespace.data_action == "fetch":
        if namespace.dataset == "rees46":
            months = rees46.parse_months(namespace.months)
            return rees46.run_fetch(repo_root, months, dry_run=namespace.dry_run, yes=namespace.yes)
        return esci.run_fetch(repo_root, dry_run=namespace.dry_run, yes=namespace.yes)
    if namespace.dataset == "rees46":
        return rees46.run_profile(repo_root, rees46.parse_months(namespace.months))
    return esci.run_profile(repo_root)


def _add_odoo_src_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--force", action="store_true", help="replace an existing .odoo-src/")
    parser.add_argument(
        "--with-translations",
        action="store_true",
        help="also copy the *.po translations (about 870 MB more; the shop is English-only)",
    )
    parser.add_argument("--dry-run", action="store_true", help="measure what would be copied, copy nothing")


def _run_odoo_src(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("odoo-src")
    if repo_root is None:
        return 1
    image = load_expected(repo_root / VERSIONS_FILE).odoo_image
    return odoosrc.run_copy(
        repo_root,
        image,
        force=namespace.force,
        with_translations=namespace.with_translations,
        dry_run=namespace.dry_run,
    )


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive whole number")
    return value


def _add_import_arguments(parser: argparse.ArgumentParser) -> None:
    targets = parser.add_subparsers(dest="import_target", metavar="<what>", required=True)
    catalog = targets.add_parser(
        "catalog",
        help="categories, vendors and products from data/processed/ into Odoo (re-runs change nothing)",
    )
    catalog.add_argument("--limit", type=_positive_int, help="only the first N products (by ESCI id)")
    catalog.add_argument("--dry-run", action="store_true", help="compare with Odoo and report; write nothing")
    catalog.add_argument(
        "--batch-size",
        type=_positive_int,
        default=catalog_import.BATCH_SIZE,
        help=f"products per JSON-2 call (default {catalog_import.BATCH_SIZE})",
    )
    verify = targets.add_parser(
        "verify",
        help="compare random imported products with their source rows (all fields, stock); read-only",
    )
    verify.add_argument(
        "--sample",
        type=_positive_int,
        default=catalog_import.VERIFY_SAMPLE,
        help=f"how many products (default {catalog_import.VERIFY_SAMPLE})",
    )
    verify.add_argument("--seed", type=int, help="base seed of the draw (default: the seed of slice.toml)")
    verify.add_argument(
        "--limit",
        type=_positive_int,
        help="draw from the first N products only, as `import catalog --limit N`",
    )


def _run_import(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("import")
    if repo_root is None:
        return 1
    if namespace.import_target == "verify":
        return catalog_import.run_verify(
            repo_root, sample=namespace.sample, seed=namespace.seed, limit=namespace.limit
        )
    return catalog_import.run_import(
        repo_root, limit=namespace.limit, dry_run=namespace.dry_run, batch_size=namespace.batch_size
    )


def _add_eval_arguments(parser: argparse.ArgumentParser) -> None:
    kinds = parser.add_subparsers(dest="eval_kind", metavar="<kind>", required=True)
    baseline = kinds.add_parser(
        "baseline-search",
        help="Odoo's own shop search on the hand-picked and all dev queries (Task 2.5; read-only)",
    )
    baseline.add_argument(
        "--no-dev",
        action="store_true",
        help="only the hand-picked queries (skip the 300 dev queries); writes the run folder, not the table",
    )
    ndcg_parser = kinds.add_parser(
        "ndcg",
        help="NDCG@10 of the search engines on a query set (Tasks 3.4 and 8.2; read-only)",
    )
    ndcg_parser.add_argument(
        "--set",
        dest="query_set",
        default=ndcg.DEV,
        help="query set: dev, dev-typo, test or test-typo (the test sets run once, after the freeze)",
    )
    ndcg_parser.add_argument(
        "--engine",
        default=",".join(ndcg.DEFAULT_ENGINES),
        help=f"comma-separated engines, or all ({', '.join(ndcg.ALL_ENGINES)}); default: protocol's three",
    )
    ndcg_parser.add_argument(
        "--mode",
        choices=ndcg.MODES,
        default=ndcg.HTTP,
        help="http: real /shop page (reported numbers); direct: Elasticsearch only; both: both + consistency",
    )
    tune = kinds.add_parser(
        "tune",
        help="one relevance-tuning experiment on the dev queries (Task 3.5; read-only, direct mode)",
    )
    tune.add_argument("variant", nargs="?", help="a variant of tools/shoptools/eval/tuning.toml")
    tune.add_argument("--list", action="store_true", help="list the variants and their decisions")
    tune.add_argument(
        "--table", action="store_true", help="rewrite the table from the run folders; run nothing"
    )
    ndcg_parser.add_argument(
        "--compare-to",
        default=None,
        help="an earlier run folder name (results/ndcg-...): paired difference with it on the same queries",
    )
    ndcg_parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="only the first N dev queries (a quick look: writes the run folder, not the table)",
    )

    hide_parser = kinds.add_parser(
        "hide", help="hide a set of products for a detection campaign, or put them back (Task 8.0c; WRITES)"
    )
    hide_parser.add_argument("--set", dest="hidden_set", choices=hidden.HIDDEN_SETS, default=None)
    direction = hide_parser.add_mutually_exclusive_group(required=True)
    direction.add_argument("--apply", action="store_true", help="unpublish the products of --set")
    direction.add_argument("--revert", action="store_true", help="publish again what was hidden")
    detection_parser = kinds.add_parser(
        "detection", help="score the lost-demand detection on one shopper run (Task 8.0c; read-only)"
    )
    detection_parser.add_argument("--run", dest="run_id", required=True, help="run ID, e.g. shoppers-...")
    detection_parser.add_argument(
        "--set",
        dest="hidden_set",
        choices=detection.SETS,
        required=True,
        help="the set hidden during the run; hidden-dev also computes the threshold grid",
    )
    detection_parser.add_argument(
        "--control", default=None, help="run ID of the campaign with nothing hidden: gives the excess flags"
    )
    spread_parser = kinds.add_parser(
        "detection-spread", help="the scored campaigns D3-D6 side by side (Task 8.3; read-only)"
    )
    spread_parser.add_argument("--main", required=True, help="run ID of D3")
    spread_parser.add_argument("--seeds", nargs="+", required=True, help="run IDs of D4 and D5")
    spread_parser.add_argument("--noisy", required=True, help="run ID of D6")
    speed_parser = kinds.add_parser(
        "speed",
        help="page times of the finished speed runs, and of the outage run (Tasks 8.4, 8.5; read-only)",
    )
    speed_parser.add_argument("--runs", nargs="+", required=True, help="run IDs of the repetitions")
    speed_parser.add_argument("--outage", default=None, help="run ID of the run with the outage")
    misses_parser = kinds.add_parser(
        "misses", help="why queries of a finished NDCG run failed (Task 8.2; sends no search)"
    )
    misses_parser.add_argument("--run", dest="run_id", required=True, help="run ID, e.g. ndcg-test-http-...")
    figures_parser = kinds.add_parser("figures", help="the figures of docs/evaluation/results.md (Task 8.6)")
    figures_parser.add_argument("--test", required=True, help="run ID of the test queries")
    figures_parser.add_argument("--typo", required=True, help="run ID of the test queries with typos")
    figures_parser.add_argument("--detection", nargs=4, required=True, help="run IDs of D3 D4 D5 D6")
    boards = kinds.add_parser(
        "dashboards", help="load time of the Kibana dashboards in a real browser (Task 8.0f; read-only)"
    )
    boards.add_argument("--from", dest="start", default="now-30d", help="start of the time range")
    boards.add_argument("--to", dest="end", default="now", help="end of the time range")
    boards.add_argument("--loads", type=int, default=dashboards.LOADS, help="counted loads per dashboard")


def _run_eval(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("eval")
    if repo_root is None:
        return 1
    if namespace.eval_kind == "hide":
        if namespace.apply != (namespace.hidden_set is not None):
            print("shop eval hide: use `--set <name> --apply`, or `--revert` alone", file=sys.stderr)
            return 2
        return hidden.run_hide(repo_root, namespace.hidden_set)
    if namespace.eval_kind == "detection":
        return detection.run_detection(repo_root, namespace.run_id, namespace.hidden_set, namespace.control)
    if namespace.eval_kind == "detection-spread":
        return detection_spread.run_spread(repo_root, namespace.main, namespace.seeds, namespace.noisy)
    if namespace.eval_kind == "speed":
        return speed.run_speed(repo_root, namespace.runs, namespace.outage)
    if namespace.eval_kind == "misses":
        return misses.run_misses(repo_root, namespace.run_id)
    if namespace.eval_kind == "figures":
        return figures.run_figures(repo_root, namespace.test, namespace.typo, namespace.detection)
    if namespace.eval_kind == "dashboards":
        if namespace.loads < 1:
            print("shop eval dashboards: --loads must be at least 1", file=sys.stderr)
            return 2
        return dashboards.run_dashboards(repo_root, namespace.start, namespace.end, namespace.loads)
    if namespace.eval_kind == "tune":
        return tuning.run_tune(
            repo_root, namespace.variant, list_only=namespace.list, table_only=namespace.table
        )
    if namespace.eval_kind == "ndcg":
        engines = (
            ndcg.ALL_ENGINES
            if namespace.engine == "all"
            else tuple(name.strip() for name in namespace.engine.split(",") if name.strip())
        )
        return ndcg.run_ndcg(
            repo_root,
            namespace.query_set,
            engines,
            namespace.mode,
            namespace.limit,
            compare_to=namespace.compare_to,
        )
    return baseline_search.run_baseline_search(repo_root, with_dev=not namespace.no_dev)


def _add_index_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="index_action", metavar="<action>", required=True)
    rebuild = actions.add_parser(
        "rebuild",
        help="load every product into a new index, check the count, move the alias (a few minutes)",
    )
    rebuild.add_argument(
        "--check",
        action="store_true",
        help="only compare the index with Odoo's product count; change nothing",
    )


def _run_index(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("index")
    if repo_root is None:
        return 1
    return index_rebuild.run_rebuild(repo_root, check_only=namespace.check)


def _add_probe_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="probe_action", metavar="<action>", required=True)
    products = actions.add_parser(
        "products",
        help="change prices and stock through Odoo's API, time until each change is searchable (FR1)",
    )
    products.add_argument("--count", type=int, default=30, help="changes to measure (default: 30)")
    products.add_argument(
        "--timeout", type=float, default=120.0, help="seconds to wait for one change (default: 120)"
    )
    products.add_argument("--seed", type=int, default=probe.SEED, help="seed of the product draw")
    event_probe = actions.add_parser(
        "events",
        help="send shop searches (traffic: probe), time until each event is searchable (FR6, Task 4.6)",
    )
    event_probe.add_argument("--count", type=int, default=200, help="events to measure (default: 200)")
    event_probe.add_argument(
        "--timeout", type=float, default=30.0, help="seconds to wait for one event (default: 30)"
    )


def _run_probe(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("probe")
    if repo_root is None:
        return 1
    if namespace.count < 1:
        print(f"shop probe {namespace.probe_action}: --count must be at least 1", file=sys.stderr)
        return 1
    if namespace.probe_action == "events":
        return probe_events.run_probe(repo_root, namespace.count, namespace.timeout)
    return probe.run_probe(repo_root, namespace.count, namespace.timeout, namespace.seed)


def _add_events_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="events_action", metavar=ACTION_METAVAR, required=True)
    actions.add_parser(
        "sample", help="send one sample search event (traffic: probe); it stays in the event stream"
    )


def _run_events(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("events")
    if repo_root is None:
        return 1
    return events.run_sample(repo_root)


def _add_kibana_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="kibana_action", metavar=ACTION_METAVAR, required=True)
    action = actions.add_parser(
        "import", help="import every kibana/*.ndjson; objects with the same id in Kibana are replaced"
    )
    action.add_argument(
        "--space", help="existing Kibana space id to import into (default: the default space)"
    )
    action = actions.add_parser("build", help="write kibana/dashboards.ndjson from the dashboards as code")
    action.add_argument("--check", action="store_true", help="only check that the file is up to date")


def _run_kibana(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("kibana")
    if repo_root is None:
        return 1
    if namespace.kibana_action == "build":
        return kibana.run_build(repo_root, check=namespace.check)
    return kibana.run_import(repo_root, space=namespace.space)


def _add_shoppers_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="shoppers_action", metavar=ACTION_METAVAR, required=True)
    action = actions.add_parser(
        "run",
        help="headless Locust run in WSL with a profile of loadtest/profiles.toml; writes results/<run-id>/",
    )
    action.add_argument("--profile", required=True, help="a profile of that file, for example smoke or speed")
    action.add_argument(
        "--traffic", help="the traffic stream of a campaign profile with several (protocol section 5.3)"
    )
    watch = actions.add_parser(
        "watch-db",
        help="sample what Odoo's database sessions wait on during a run; writes results/pgwatch-<time>/",
    )
    watch.add_argument("--seconds", type=int, required=True, help="how long to sample")
    watch.add_argument("--interval", type=int, default=2, help="seconds between samples (default 2)")
    watch.add_argument(
        "--dump-after",
        type=float,
        default=45,
        help="ask Odoo for its stacks when a transaction is this old, in seconds (default 45)",
    )


def _run_shoppers(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("shoppers")
    if repo_root is None:
        return 1
    if namespace.shoppers_action == "watch-db":
        return pg_watch.watch(repo_root, namespace.seconds, namespace.interval, namespace.dump_after)
    return shoppers_run.run_shoppers(repo_root, namespace.profile, namespace.traffic)


def _add_scenario_arguments(parser: argparse.ArgumentParser) -> None:
    scenarios = parser.add_subparsers(dest="scenario_name", metavar="<scenario>", required=True)
    full_loop = scenarios.add_parser(
        "full-loop",
        help="virtual shoppers click a product -> it sells out -> job -> proposal -> approve -> confirm -> "
        "receipt -> in stock again, timed; leaves its records in Odoo",
    )
    full_loop.add_argument(
        "--auto",
        action="store_true",
        help="approve, confirm and receive over JSON-2 instead of waiting for the buyer in Odoo",
    )
    full_loop.add_argument(
        "--shoppers",
        type=int,
        default=scenario.DEFAULT_SHOPPERS,
        help=f"virtual shoppers, one click each (default: {scenario.DEFAULT_SHOPPERS})",
    )
    full_loop.add_argument(
        "--wait",
        type=float,
        default=scenario.DEFAULT_WAIT_SECONDS,
        help=f"seconds to wait for each buyer step (default: {scenario.DEFAULT_WAIT_SECONDS:g})",
    )
    full_loop.add_argument("--seed", type=int, default=scenario.SEED, help="seed of the product draw")


def _run_scenario(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("scenario")
    if repo_root is None:
        return 1
    if namespace.shoppers < 1 or namespace.wait <= 0:
        print("shop scenario full-loop: --shoppers must be at least 1 and --wait above 0", file=sys.stderr)
        return 1
    return scenario.run_full_loop(
        repo_root, namespace.auto, namespace.shoppers, namespace.wait, namespace.seed
    )


def _add_replay_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "action",
        nargs="?",
        choices=["summary"],
        help="summary: write results/summary/rees46-volume.md from a run (Task 7.4)",
    )
    parser.add_argument(
        "run", nargs="?", metavar="RUN_ID", help="summary only: the run (default: the latest)"
    )
    parser.add_argument("--from", dest="start", help="first event time, UTC: 2019-10-01 or 2019-10-01T10:00")
    parser.add_argument("--to", dest="end", help="end, UTC, excluded; a bare date means the end of that day")
    parser.add_argument(
        "--speed", type=float, help="replay speed: 60 = one hour of 2019 in one minute (greater than 0)"
    )
    parser.add_argument("--max-rate", type=float, help="cap on the average events/s (default: none)")
    parser.add_argument(
        "--batch",
        type=int,
        help=f"events per bulk request (1-{replay.MAX_BATCH:,}, default {replay.DEFAULT_BATCH:,})",
    )
    parser.add_argument(
        "--resume",
        nargs="?",
        const="",
        metavar="RUN_ID",
        help="go on with a stopped run after its checkpoint (default: the latest unfinished one)",
    )


def _run_replay(namespace: argparse.Namespace) -> int:
    repo_root = _repo_root("replay")
    if repo_root is None:
        return 1
    if namespace.action == "summary":
        return replay.run_summary(repo_root, namespace.run)
    return replay.run_replay(
        repo_root,
        replay.Request(
            start=namespace.start,
            end=namespace.end,
            speed=namespace.speed,
            max_rate=namespace.max_rate,
            batch=namespace.batch,
            resume=namespace.resume,
        ),
    )


# command -> (function adding its arguments, function running it)
IMPLEMENTED_COMMANDS: dict[
    str, tuple[Callable[[argparse.ArgumentParser], None], Callable[[argparse.Namespace], int]]
] = {
    "doctor": (_add_doctor_arguments, _run_doctor),
    "lint": (_add_no_arguments, _run_lint),
    "env": (_add_env_arguments, _run_env),
    "up": (_add_up_arguments, _run_up),
    "down": (_add_no_arguments, _run_down),
    "status": (_add_no_arguments, _run_status),
    "logs": (_add_logs_arguments, _run_logs),
    "db": (_add_db_arguments, _run_db),
    "snapshot": (_add_snapshot_arguments, _run_snapshot),
    "test": (_add_test_arguments, _run_test),
    "odoo-src": (_add_odoo_src_arguments, _run_odoo_src),
    "data": (_add_data_arguments, _run_data),
    "import": (_add_import_arguments, _run_import),
    "eval": (_add_eval_arguments, _run_eval),
    "index": (_add_index_arguments, _run_index),
    "probe": (_add_probe_arguments, _run_probe),
    "events": (_add_events_arguments, _run_events),
    "kibana": (_add_kibana_arguments, _run_kibana),
    "shoppers": (_add_shoppers_arguments, _run_shoppers),
    "scenario": (_add_scenario_arguments, _run_scenario),
    "replay": (_add_replay_arguments, _run_replay),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shop",
        description="Tools for the Odoo search and lost-demand project.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    for name, (help_text, task) in PLANNED_COMMANDS.items():
        command = subparsers.add_parser(name, help=f"{help_text} [Task {task}]")
        if name in IMPLEMENTED_COMMANDS:
            add_arguments, _ = IMPLEMENTED_COMMANDS[name]
            add_arguments(command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    # Placeholders accept any arguments, so the message names the missing task instead of a usage error.
    namespace, extra_args = parser.parse_known_args(argv)
    implemented = IMPLEMENTED_COMMANDS.get(namespace.command)
    passes_args = namespace.command == "test" and getattr(namespace, "test_suite", None) in (
        "tools",
        "events",
    )
    namespace.extra_args = extra_args
    if extra_args and not passes_args and (namespace.command is None or implemented is not None):
        parser.error(f"unrecognized arguments: {' '.join(extra_args)}")
    if namespace.command is None:
        parser.print_help()
        return 0
    if implemented is not None:
        _, run = implemented
        return run(namespace)

    _, task = PLANNED_COMMANDS[namespace.command]
    print(
        f"shop {namespace.command}: not implemented yet (planned in Task {task}, see docs/ai/05_ROADMAP.md).",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
