"""REES46 eCommerce behavior data: `shop data fetch rees46` and `shop data profile rees46` (Task 7.1).

Source: Kaggle dataset `mkechinov/ecommerce-behavior-data-from-multi-category-store` (version 8), one CSV per month,
downloaded with the Kaggle CLI pinned in docs/setup/versions.toml (`uvx --from kaggle==<pin>`, no global install).
Kaggle serves a large single file inside a zip of the same name (`2019-Oct.csv.zip`); the archive is kept as
downloaded, untouched, and read as a stream (supervisor's choice 2026-12-17: about 1.6 GB on disk for October
instead of 5.7 GB). Kaggle publishes no checksums: the archive's SHA-256 and size are recorded in
data/manifest.toml at the first download, after the zip's own CRC check passed.

Credentials are the supervisor's (docs/ai/06 "Human-only actions"): the Kaggle CLI finds them itself
(`KAGGLE_API_TOKEN`, `~/.kaggle/access_token` or the legacy `~/.kaggle/kaggle.json`). This module only checks that
one of them exists; it never reads, prints or copies a token.

Usage rules (ADR-012): academic use only, raw files stay in data/raw/ (git-ignored), only aggregates are published.
The profile reads the CSV in blocks with bounded memory and writes counts only (no rows, no `user_id`) to
results/summary/rees46-profile.md.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import tomllib
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from shoptools.data.download import sha256_of
from shoptools.data.manifest import ManifestEntry, ManifestError, read_manifest, upsert_entries
from shoptools.doctor.expected import VERSIONS_FILE, load_expected

RAW_DIR = Path("data") / "raw" / "rees46"
STAGING_DIR = RAW_DIR / ".download"
PROFILE_FILE = Path("results") / "summary" / "rees46-profile.md"
DATASET_URL = "https://www.kaggle.com/datasets/{dataset}"
COLUMNS = (
    "event_time",
    "event_type",
    "product_id",
    "category_id",
    "category_code",
    "brand",
    "price",
    "user_id",
    "user_session",
)
PROFILE_COLUMNS = ("event_time", "event_type", "product_id", "category_id", "category_code", "brand", "user_session")
EVENT_TYPES = ("view", "cart", "remove_from_cart", "purchase")
ASSUMED_MBIT_S = 30  # for the time estimate only
DISK_MARGIN_BYTES = 2 * 1024**3  # on top of the doctor's minimum free disk
SIZE_TOLERANCE = 0.05  # the CSV inside the archive vs the size on the Kaggle page
VOLUME_TARGET = 10_000_000  # 04 §11.5
CSV_BLOCK_BYTES = 64 * 1024 * 1024
SESSION_COMPACT_EVERY = 64  # blocks: the session hashes are de-duplicated this often (bounded memory)

Runner = Callable[[list[str]], int]  # command -> exit code (output goes straight to the terminal or the log)


class Rees46Error(Exception):
    """A pin, the credentials, the disk, a download or the dataset itself is not as expected."""


@dataclass(frozen=True)
class PinnedFile:
    month: str
    name: str  # the CSV name on Kaggle, e.g. 2019-Oct.csv
    csv_bytes: int  # approximate, from the Kaggle page
    archive_bytes: int  # approximate, for the estimate only

    @property
    def archive_name(self) -> str:
        return self.name + ".zip"

    @property
    def relative_path(self) -> str:
        return (RAW_DIR / self.archive_name).as_posix()


@dataclass(frozen=True)
class Rees46Pin:
    dataset: str
    version: int
    license: str
    kaggle_cli: str
    default_months: tuple[str, ...]
    files: tuple[PinnedFile, ...]
    kaggle_with: tuple[str, ...] = ()  # undeclared runtime dependencies of the pinned CLI

    @property
    def page_url(self) -> str:
        return DATASET_URL.format(dataset=self.dataset)

    def select(self, months: Iterable[str] | None) -> list[PinnedFile]:
        wanted = list(months) if months else list(self.default_months)
        by_month = {file.month: file for file in self.files}
        unknown = [month for month in wanted if month not in by_month]
        if unknown:
            raise Rees46Error(f"unknown month(s) {unknown}; known: {sorted(by_month)}")
        return [by_month[month] for month in dict.fromkeys(wanted)]

    def kaggle_command(self, *args: str) -> list[str]:
        extras = [part for requirement in self.kaggle_with for part in ("--with", requirement)]
        return ["uvx", "--from", f"kaggle=={self.kaggle_cli}", *extras, "kaggle", *args]


def load_pin(repo_root: Path) -> Rees46Pin:
    try:
        data = tomllib.loads((repo_root / VERSIONS_FILE).read_text(encoding="utf-8"))["datasets"]["rees46"]
        files = tuple(
            PinnedFile(row["month"], row["name"], int(row["csv_bytes"]), int(row["archive_bytes"]))
            for row in data["files"]
        )
        return Rees46Pin(
            data["dataset"],
            int(data["version"]),
            data["license"],
            data["kaggle_cli"],
            tuple(data["default_months"]),
            files,
            tuple(data.get("kaggle_with", ())),
        )
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError, ValueError) as error:
        raise Rees46Error(f"no valid [datasets.rees46] pin in {VERSIONS_FILE}: {error}") from error


def parse_months(text: str | None) -> list[str] | None:
    if not text:
        return None
    return [part.strip().lower() for part in text.split(",") if part.strip()]


# --- credentials (presence only) ---------------------------------------------------------------------------


def credential_source(environ: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Where the Kaggle CLI will find a credential, or None. Never reads the credential itself."""
    environ = dict(os.environ) if environ is None else environ
    home = Path.home() if home is None else home
    if environ.get("KAGGLE_API_TOKEN"):
        return "KAGGLE_API_TOKEN (environment)"
    if environ.get("KAGGLE_USERNAME") and environ.get("KAGGLE_KEY"):
        return "KAGGLE_USERNAME and KAGGLE_KEY (environment, legacy)"
    folder = Path(environ["KAGGLE_CONFIG_DIR"]) if environ.get("KAGGLE_CONFIG_DIR") else home / ".kaggle"
    for name in ("access_token", "kaggle.json"):
        if (folder / name).is_file():
            return f"{folder / name}"
    return None


CREDENTIAL_HINT = (
    "No Kaggle credential found. Supervisor: on https://www.kaggle.com/settings/api click 'Generate New Token' and "
    "save it in %USERPROFILE%\\.kaggle\\access_token (or set KAGGLE_API_TOKEN); accept the dataset's terms on its "
    "Kaggle page if asked. Never put the token in the repository."
)


# --- fetch -------------------------------------------------------------------------------------------------


def recorded_and_present(repo_root: Path, file: PinnedFile, entries: dict[str, ManifestEntry]) -> bool:
    entry = entries.get(file.relative_path)
    path = repo_root / file.relative_path
    return entry is not None and path.is_file() and path.stat().st_size == entry.size_bytes


def plan_lines(pin: Rees46Pin, repo_root: Path, selected: list[PinnedFile], to_fetch: list[PinnedFile]) -> list[str]:
    missing = sum(file.archive_bytes for file in to_fetch)
    free = shutil.disk_usage(repo_root).free
    minutes = missing * 8 / (ASSUMED_MBIT_S * 1e6) / 60
    lines = [
        f"REES46, Kaggle {pin.dataset} version {pin.version} into {RAW_DIR.as_posix()}/ "
        f"(kept as zip archives; Kaggle CLI {pin.kaggle_cli} through uvx)",
        f"License: {pin.license}",
    ]
    for file in selected:
        state = "download" if file in to_fetch else "already fetched and recorded, skipped"
        lines.append(
            f"  {file.archive_name:18} about {file.archive_bytes / 1e9:4.1f} GB "
            f"(CSV inside about {file.csv_bytes / 1e9:4.1f} GB)  {state}"
        )
    lines.append(
        f"To download: about {missing / 1e9:.1f} GB, about {minutes:.0f} min at {ASSUMED_MBIT_S} Mbit/s; "
        f"free disk {free / 1e9:.1f} GB, about {(free - missing) / 1e9:.1f} GB after."
    )
    return lines


def check_disk(repo_root: Path, to_fetch: list[PinnedFile], minimum_free_bytes: float) -> None:
    # The staging copy is renamed into place (same folder tree), so one archive's size is needed at a time.
    needed = sum(file.archive_bytes for file in to_fetch)
    free = shutil.disk_usage(repo_root).free
    floor = minimum_free_bytes + DISK_MARGIN_BYTES
    if free - needed < floor:
        raise Rees46Error(
            f"not enough free disk: {free / 1e9:.1f} GB free, about {needed / 1e9:.1f} GB to download, and at least "
            f"{floor / 1e9:.1f} GB must stay free (doctor minimum + 2 GB margin)"
        )


def run_subprocess(command: list[str]) -> int:
    return subprocess.run(command, check=False).returncode  # noqa: S603 (fixed argument list, no shell)


def verify_archive(path: Path, file: PinnedFile) -> int:
    """Check the zip holds the CSV, its size is plausible and every CRC matches. Returns the CSV's size."""
    try:
        with zipfile.ZipFile(path) as archive:
            members = {info.filename: info for info in archive.infolist()}
            if file.name not in members:
                raise Rees46Error(f"{path.name} has no member {file.name}; members: {sorted(members)[:5]}")
            size = members[file.name].file_size
            if abs(size - file.csv_bytes) > SIZE_TOLERANCE * file.csv_bytes:
                raise Rees46Error(
                    f"{file.name} inside {path.name} is {size:,} bytes, expected about {file.csv_bytes:,} "
                    "(Kaggle page): another dataset version?"
                )
            bad = archive.testzip()
            if bad is not None:
                raise Rees46Error(f"{path.name}: CRC error in {bad}; delete it and fetch again")
            return size
    except zipfile.BadZipFile as error:
        raise Rees46Error(f"{path.name} is not a complete zip archive: {error}") from error


def run_fetch(
    repo_root: Path,
    months: list[str] | None = None,
    dry_run: bool = False,
    yes: bool = False,
    ask: Callable[[str], str] = input,
    runner: Runner = run_subprocess,
    write: Callable[[str], None] = sys.stdout.write,
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> int:
    started = time.monotonic()
    try:
        pin = load_pin(repo_root)
        selected = pin.select(months)
        entries = {entry.path: entry for entry in read_manifest(repo_root)}
        to_fetch = [file for file in selected if not recorded_and_present(repo_root, file, entries)]
        for line in plan_lines(pin, repo_root, selected, to_fetch):
            write(line + "\n")
        source = credential_source(environ, home)
        write(f"Kaggle credential: {source or 'none found'}\n")
        if dry_run or not to_fetch:
            if not to_fetch:
                write("Nothing to download.\n")
            return 0
        if source is None:
            raise Rees46Error(CREDENTIAL_HINT)
        minimum = load_expected(repo_root / VERSIONS_FILE).disk_free_gb_fail * 1e9
        check_disk(repo_root, to_fetch, minimum)
        if not yes and ask("Download now? Type 'yes' to continue: ").strip().lower() != "yes":
            write("Nothing downloaded.\n")
            return 1
        for file in to_fetch:
            _fetch_one(repo_root, pin, file, runner, write)
    except (Rees46Error, ManifestError, OSError) as error:
        print(f"\nshop data fetch rees46: {error}", file=sys.stderr)
        return 1
    write(
        f"REES46 ready in {RAW_DIR.as_posix()}/ ({len(to_fetch)} downloaded) in {time.monotonic() - started:.0f} s; "
        "provenance in data/manifest.toml. Next: `uv run shop data profile rees46`.\n"
    )
    return 0


def _fetch_one(repo_root: Path, pin: Rees46Pin, file: PinnedFile, runner: Runner, write: Callable[[str], None]) -> None:
    staging = repo_root / STAGING_DIR
    staging.mkdir(parents=True, exist_ok=True)
    staged = staging / file.archive_name
    staged.unlink(missing_ok=True)  # a previous attempt's leftover is never trusted
    write(f"Downloading {file.name} …\n")
    started = time.monotonic()
    command = pin.kaggle_command(
        "datasets", "download", pin.dataset, "-f", file.name, "-p", str(staging), "-o"
    )
    code = runner(command)
    if code != 0:
        raise Rees46Error(
            f"the Kaggle CLI exited with {code}; see its output above (403: accept the dataset's terms on its "
            "Kaggle page; 401: the token is missing or revoked)"
        )
    if not staged.is_file():
        found = sorted(path.name for path in staging.iterdir())
        raise Rees46Error(f"the Kaggle CLI wrote no {staged.name} (found: {found})")
    seconds = time.monotonic() - started
    write(f"  downloaded {staged.stat().st_size / 1e9:.2f} GB in {seconds:.0f} s; checking the zip CRCs …\n")
    csv_size = verify_archive(staged, file)
    checksum = sha256_of(staged)
    target = repo_root / file.relative_path
    os.replace(staged, target)
    _record(repo_root, pin, file, target.stat().st_size, checksum)
    write(f"  {file.archive_name}: CRCs verified ({file.name} {csv_size:,} bytes inside), SHA-256 recorded\n")


def _record(repo_root: Path, pin: Rees46Pin, file: PinnedFile, size: int, checksum: str) -> None:
    upsert_entries(
        repo_root,
        [
            ManifestEntry(
                path=file.relative_path,
                source_url=f"{pin.page_url} (file {file.name}, Kaggle CLI {pin.kaggle_cli})",
                version=f"{pin.dataset}@{pin.version}",
                sha256=checksum,
                size_bytes=size,
                license=pin.license,
                downloaded_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        ],
    )


# --- profile -----------------------------------------------------------------------------------------------


TIME_FORMAT = "%Y-%m-%d %H:%M:%S UTC"


@dataclass
class Order:
    """Row order of one file by `event_time`: the replay (Task 7.3) paces and resumes in row order."""

    rows: int = 0
    backward: int = 0  # rows whose event_time is earlier than the row before
    max_back_seconds: float = 0.0  # the largest of those steps back
    ties: int = 0  # rows with the same event_time as the row before
    last: str | None = None  # the previous batch's last event_time

    def add(self, times) -> None:  # a pyarrow string array, no nulls expected
        import pyarrow as pa
        import pyarrow.compute as pc

        if len(times) == 0:
            return
        self.rows += len(times)
        previous = times[:-1] if self.last is None else pa.concat_arrays([pa.array([self.last]), times[:-1]])
        current = times if self.last is not None else times[1:]
        back = pc.less(current, previous)
        self.backward += pc.sum(back).as_py() or 0
        self.ties += pc.sum(pc.equal(current, previous)).as_py() or 0
        if pc.any(back).as_py():
            later = pc.strptime(pc.filter(previous, back), format=TIME_FORMAT, unit="s")
            earlier = pc.strptime(pc.filter(current, back), format=TIME_FORMAT, unit="s")
            seconds = pc.subtract(later.cast(pa.int64()), earlier.cast(pa.int64()))
            self.max_back_seconds = max(self.max_back_seconds, float(pc.max(seconds).as_py()))
        self.last = times[-1].as_py()


@dataclass
class Profile:
    """Aggregates only. Memory: distinct categories and products, and one 64-bit hash per session."""

    rows: int = 0
    per_day_type: Counter[tuple[str, str]] = field(default_factory=Counter)
    first_time: str | None = None
    last_time: str | None = None
    empty_category_code: int = 0
    empty_brand: int = 0
    category_ids: set[str] = field(default_factory=set)
    category_codes: set[str] = field(default_factory=set)
    products: set[int] = field(default_factory=set)
    session_hash_chunks: list = field(default_factory=list)  # pyarrow int64 arrays, de-duplicated at the end
    csv_bytes: dict[str, int] = field(default_factory=dict)
    order: dict[str, Order] = field(default_factory=dict)  # per file: is it sorted by event_time (replay, 7.3)?

    def sessions(self) -> int:
        import pyarrow as pa
        import pyarrow.compute as pc

        if not self.session_hash_chunks:
            return 0
        return len(pc.unique(pa.chunked_array(self.session_hash_chunks, type=pa.int64())))


@contextmanager
def open_csv_stream(path: Path, member: str) -> Iterator[BinaryIO]:
    """The CSV inside a zip archive (as Kaggle serves it), or a plain CSV."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive, archive.open(member) as stream:
            yield stream
    else:
        with path.open("rb") as stream:
            yield stream


def _batches(
    stream: BinaryIO, columns: tuple[str, ...] = PROFILE_COLUMNS, types: dict | None = None
) -> Iterator:
    """Record batches of `columns` (strings unless `types` says otherwise), one CSV block at a time."""
    import pyarrow as pa
    import pyarrow.csv as pv  # data group; imported here so the rest of the CLI works without it

    column_types = {name: pa.string() for name in columns}
    column_types.update({"product_id": pa.int64()} if types is None else types)
    reader = pv.open_csv(
        stream,
        read_options=pv.ReadOptions(block_size=CSV_BLOCK_BYTES),
        convert_options=pv.ConvertOptions(
            column_types=column_types, include_columns=list(columns), strings_can_be_null=True
        ),
    )
    found = tuple(reader.schema.names)
    if found != columns:
        raise Rees46Error(f"unexpected CSV columns {found}")
    yield from reader


def check_header(stream: BinaryIO) -> None:
    header = stream.readline().decode("utf-8").strip().split(",")
    if tuple(header) != COLUMNS:
        raise Rees46Error(f"unexpected CSV header {header}; expected {list(COLUMNS)}")


def add_file(result: Profile, path: Path, member: str) -> None:
    import pyarrow as pa
    import pyarrow.compute as pc

    with open_csv_stream(path, member) as stream:
        check_header(stream)
    order = result.order.setdefault(member, Order())
    with open_csv_stream(path, member) as stream:
        for batch in _batches(stream):
            table = pa.Table.from_batches([batch])
            result.rows += table.num_rows
            order.add(table["event_time"].combine_chunks())
            day = pc.utf8_slice_codeunits(table["event_time"], 0, 10)
            grouped = pa.table({"day": day, "type": table["event_type"]}).group_by(["day", "type"]).aggregate(
                [([], "count_all")]
            )
            for row_day, row_type, count in zip(
                grouped["day"].to_pylist(), grouped["type"].to_pylist(), grouped["count_all"].to_pylist(), strict=True
            ):
                result.per_day_type[(row_day or "?", row_type or "?")] += count
            bounds = pc.min_max(table["event_time"]).as_py()
            if bounds["min"] is not None:
                result.first_time = min(filter(None, (result.first_time, bounds["min"])))
                result.last_time = max(filter(None, (result.last_time, bounds["max"])))
            result.empty_category_code += table["category_code"].null_count
            result.empty_brand += table["brand"].null_count
            result.category_ids.update(v for v in pc.unique(table["category_id"]).to_pylist() if v)
            result.category_codes.update(v for v in pc.unique(table["category_code"]).to_pylist() if v)
            result.products.update(v for v in pc.unique(table["product_id"]).to_pylist() if v is not None)
            sessions = pc.unique(table["user_session"]).to_pylist()
            # Python's string hash: 64 bits, stable within this process, enough to count distinct sessions.
            result.session_hash_chunks.append(pa.array([hash(s) for s in sessions if s], type=pa.int64()))
            if len(result.session_hash_chunks) >= SESSION_COMPACT_EVERY:
                result.session_hash_chunks = [pc.unique(pa.chunked_array(result.session_hash_chunks, type=pa.int64()))]


def render_profile(result: Profile, entries: list[ManifestEntry], seconds: float) -> str:
    types = sorted({event_type for _, event_type in result.per_day_type}, key=_type_order)
    days = sorted({day for day, _ in result.per_day_type})
    per_month: Counter[tuple[str, str]] = Counter()
    for (day, event_type), count in result.per_day_type.items():
        per_month[(day[:7], event_type)] += count
    months = sorted({month for month, _ in per_month})
    lines = [
        "# REES46 profile",
        "",
        "Generated by `uv run shop data profile rees46` (Task 7.1). Aggregates only, no rows, no `user_id`",
        "(ADR-012). Dates are the file's own (UTC, 2019), before any replay time shift. Source archives and their",
        "SHA-256 in `data/manifest.toml`:",
        "",
    ]
    lines += [
        f"- `{entry.path}` — {entry.version}, {entry.size_bytes:,} bytes, `{entry.sha256[:12]}…`" for entry in entries
    ]
    lines += [f"- CSV inside `{name}`: {size:,} bytes" for name, size in sorted(result.csv_bytes.items())]
    lines += [
        "",
        "## Totals",
        "",
        f"- events: {result.rows:,}; first `{result.first_time}`, last `{result.last_time}`",
        f"- distinct sessions (`user_session`): {result.sessions():,}; distinct products: {len(result.products):,}",
        f"- distinct `category_id`: {len(result.category_ids):,}; distinct `category_code`: "
        f"{len(result.category_codes):,}",
        f"- empty `category_code` (mapped to `category_id`, `04` §7): {_share(result.empty_category_code, result.rows)}",
        f"- empty `brand`: {_share(result.empty_brand, result.rows)}",
        f"- profile time: {seconds:.0f} s",
        "",
        "## Row order by `event_time` (the replay paces and resumes in row order, Task 7.3)",
        "",
        "| file | rows earlier than the row before | largest step back | rows with the same time as the row before |",
        "|---|---:|---:|---:|",
    ]
    lines += [
        f"| `{name}` | {order.backward:,} | {order.max_back_seconds:,.0f} s | {_share(order.ties, order.rows)} |"
        for name, order in sorted(result.order.items())
    ]
    lines += [
        "",
        "## Events per month and type",
        "",
        "| month | " + " | ".join(types) + " | total |",
        "|---|" + "---:|" * (len(types) + 1),
    ]
    for month in months:
        counts = [per_month[(month, event_type)] for event_type in types]
        lines.append(f"| {month} | " + " | ".join(f"{c:,}" for c in counts) + f" | {sum(counts):,} |")
    lines += [
        "",
        f"## Events per day (cumulative: when the replay reaches the {VOLUME_TARGET:,} events of `04` §11.5)",
        "",
        "| day | " + " | ".join(types) + " | total | cumulative |",
        "|---|" + "---:|" * (len(types) + 2),
    ]
    cumulative = 0
    for day in days:
        counts = [result.per_day_type[(day, event_type)] for event_type in types]
        cumulative += sum(counts)
        lines.append(
            f"| {day} | " + " | ".join(f"{c:,}" for c in counts) + f" | {sum(counts):,} | {cumulative:,} |"
        )
    return "\n".join(lines) + "\n"


def _type_order(event_type: str) -> tuple[int, str]:
    return (EVENT_TYPES.index(event_type) if event_type in EVENT_TYPES else len(EVENT_TYPES), event_type)


def _share(count: int, total: int) -> str:
    return f"{count:,} ({count / total:.1%})" if total else "0"


def run_profile(
    repo_root: Path, months: list[str] | None = None, write: Callable[[str], None] = sys.stdout.write
) -> int:
    started = time.monotonic()
    try:
        pin = load_pin(repo_root)
        entries = {entry.path: entry for entry in read_manifest(repo_root)}
        selected = pin.select(months)
        missing = [file.name for file in selected if not recorded_and_present(repo_root, file, entries)]
        if missing:
            raise Rees46Error(f"not fetched and recorded yet: {missing}; run `uv run shop data fetch rees46` first")
        result = Profile()
        for file in selected:
            path = repo_root / file.relative_path
            with zipfile.ZipFile(path) as archive:
                result.csv_bytes[file.name] = archive.getinfo(file.name).file_size
            write(f"Reading {file.archive_name} …\n")
            add_file(result, path, file.name)
        target = repo_root / PROFILE_FILE
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".md.tmp")
        recorded = [entries[file.relative_path] for file in selected]
        text = render_profile(result, recorded, time.monotonic() - started)
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(target)
    except (Rees46Error, ManifestError, OSError, zipfile.BadZipFile, KeyError) as error:
        print(f"shop data profile rees46: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # pyarrow's parse errors (ArrowInvalid) without importing pyarrow at module level
        if type(error).__module__.startswith("pyarrow"):
            print(f"shop data profile rees46: the CSV could not be parsed: {error}", file=sys.stderr)
            return 1
        raise
    write(
        f"Profile written to {PROFILE_FILE.as_posix()} in {time.monotonic() - started:.0f} s "
        f"({result.rows:,} events).\n"
    )
    return 0
