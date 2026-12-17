# Data

Datasets are **never committed** (ADR-012). This folder holds only this file and `manifest.toml`
(source URL, version, SHA-256, size, license and download date of every file).

| Folder | Content |
|---|---|
| `raw/` | Untouched downloads, never modified |
| `interim/` | Intermediate Parquet files |
| `processed/` | Catalog slice, query sets, qrels, hidden set, id map |

## Datasets

| Dataset | How to get it | License |
|---|---|---|
| Amazon Shopping Queries Dataset (ESCI) | `uv run shop data fetch esci` (Task 2.1) — 1.16 GB from the repository's Git LFS storage at the commit pinned in `docs/setup/versions.toml`, each file checked against its pinned size and SHA-256; `uv run shop data profile esci` writes `results/summary/esci-profile.md` | Apache-2.0 |
| REES46 eCommerce behavior data | `uv run shop data fetch rees46` (Task 7.1) — needs your own Kaggle account and token; October 2019 only by default (`--months oct,nov` adds November): about 1.6 GB zip, kept compressed (CSV inside about 5.7 GB); `uv run shop data profile rees46` writes `results/summary/rees46-profile.md` | "Data files © Original Authors": academic analysis only, never redistributed (ADR-012) |

Citation: Reddy et al., *Shopping Queries Dataset: A Large-Scale ESCI Benchmark for Improving Product Search* (2022);
REES46 Marketing Platform, *eCommerce behavior data from multi category store* (Kaggle). Exact references are recorded
with the downloads.

## ESCI download, step by step

1. `uv run shop data fetch esci --dry-run`: files, sizes, free disk and a time estimate; nothing is downloaded.
2. `uv run shop data fetch esci`: asks, then downloads into `data/raw/esci/`. Each file is written to `<name>.part`,
   resumed after an interruption (run the command again), and renamed only when its size and SHA-256 match.
   Files already present and correct are skipped. The entries in `manifest.toml` are written at the end.
3. `uv run shop doctor --section data`: size, Parquet markers (a Git LFS pointer file is detected) and manifest.

## REES46 download, step by step (Task 7.1)

1. Once, by hand: a Kaggle account; on https://www.kaggle.com/settings/api "Generate New Token", saved in
   `%USERPROFILE%\.kaggle\access_token` (or the `KAGGLE_API_TOKEN` environment variable); accept the dataset's terms on
   its Kaggle page if asked. Never put the token in the repository.
2. `uv run shop data fetch rees46 --dry-run`: files, approximate sizes, free disk after, time estimate, and whether a
   credential was found (its location only, never its content); nothing is downloaded.
3. `uv run shop data fetch rees46`: refuses if free disk would fall under the doctor's minimum (20 GB) + 2 GB; asks;
   runs the pinned Kaggle CLI (`uvx --from kaggle==2.2.5`) into `raw/rees46/.download/`; checks the zip (member name,
   size close to the Kaggle page's, every CRC); moves it to `raw/rees46/2019-Oct.csv.zip` and records its size and
   SHA-256 in `manifest.toml` (Kaggle publishes no checksums: they are recorded at the first download). An interrupted
   download starts again from zero.
4. The archive is never unzipped: the profile (and the replay reader, Task 7.2) stream the CSV from inside it.
5. `uv run shop data preview rees46 [--from 2019-10-01] [--to 2019-10-01T12:00] [--limit 3] [--count]` (Task 7.2):
   rows of the archive mapped to canonical events (`04` §7), printed as JSON lines (20 at most), or with `--count`
   the number of events in the range and the reading speed. Nothing is sent to Elasticsearch; needs
   `EVENT_HASH_SECRET` in `.env` (the sessions are hashed as the shop's are).
6. `uv run shop data profile rees46`: aggregates only (events per month, type and day, distinct sessions, products and
   categories, empty `category_code` and `brand`); no rows, no `user_id`.
7. `uv run shop doctor --section data`: size and zip signature against the manifest.

## Catalog slice and query sets (Task 2.3a)

1. `uv run shop data build-slice --dry-run`: checks the ESCI files are present, selects the dev and test queries and
   counts their judgments; writes nothing.
2. `uv run shop data build-slice`: checks the ESCI files against their pinned SHA-256, then writes into `processed/`
   `queries-dev.parquet`, `queries-test.parquet`, `queries-test-typo.parquet`, `qrels.parquet`, `catalog.parquet` and,
   last, `slice-manifest.json`; aggregates in `results/summary/slice-report.md`. About 15–25 s, under 0.7 GiB of memory.
3. Same seed and settings (`tools/shoptools/data/slice.toml`) give the same SHA-256 for every output: compare two runs.

The same command also builds the shop catalog (Task 2.3b): `products.parquet` with **synthetic** category, price,
stock and vendor, `vendors.parquet`, the hidden sets `hidden-test.parquet` and `hidden-dev.parquet` and
`out-of-stock.parquet`; aggregates in `results/summary/enrichment-report.md`. About 15–30 s and under 0.8 GiB in total.

## Catalog import into Odoo (Tasks 2.4a, 2.4b)

1. `uv run shop import catalog --dry-run`: compares `processed/products.parquet` with the shop database; writes nothing.
2. `uv run shop import catalog` (`--limit N` for a first try): categories, vendors, products and their stock (an
   inventory adjustment) through Odoo's JSON-2 API; writes `processed/odoo_id_map.parquet` and
   `results/summary/catalog-import.md`. A re-run changes nothing; a stopped run resumes.
3. `uv run shop import verify`: compares 10 seeded random products with their source rows, stock included.
4. `uv run shop snapshot save baseline-catalog`: the state every evaluation campaign restores.
