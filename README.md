# Search and lost-demand analysis for an Odoo online shop

[![CI](https://github.com/akramnemri/odoo-search-lost-demand/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/akramnemri/odoo-search-lost-demand/actions/workflows/ci.yml)

School project (ERP + Big Data). An Odoo 19 Community shop whose search runs on Elasticsearch, and which turns
every search, click, add-to-cart and purchase into restocking decisions inside Odoo.

- Elasticsearch-powered shop search with typo tolerance, synonyms and in-stock ranking, falling back to Odoo's search
- Live events and Kibana dashboards (free Basic license)
- A lost-demand job that finds zero-result searches and out-of-stock demand, and proposes draft purchase orders
- Evaluation on real shopping queries (Amazon ESCI) and large-scale behavior data (REES46)

**Status:** the shop, the dashboards, the lost-demand job and the evaluation are finished (version 1.0).
Results: [`docs/evaluation/results.md`](docs/evaluation/results.md). Progress: [`docs/progress/STATUS.md`](docs/progress/STATUS.md).

## What you need

- A computer with **16 GB of memory** (8 GB works without Kibana, see "Good to know") and **40 GB of free disk**. The project
  takes about 15 GB, and the final check wants 20 GB to stay free.
- [Git](https://git-scm.com/downloads).
- Docker with Compose: [Docker Desktop](https://docs.docker.com/get-started/get-docker/) on Windows and macOS (started, with 8 GB of
  memory), or Docker Engine on Linux.
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python and the project's tools. On Windows:
  `winget install --id astral-sh.uv -e`. On macOS and Linux:

  <!-- fresh-machine: Install uv -->
  ```bash
  curl --proto '=https' -LsSf https://astral.sh/uv/install.sh | sh
  ```

  Then open a new terminal.
- On Linux only, a setting that Elasticsearch needs (it lasts until the next restart; to keep it, see
  [`TROUBLESHOOTING.md`](docs/setup/TROUBLESHOOTING.md)):

  <!-- fresh-machine: Linux setting for Elasticsearch -->
  ```bash
  sudo sysctl -w vm.max_map_count=262144
  ```

The ports 8069, 8072, 9200 and 5601 must be free. No account or key is needed.

## Quick start

Run the commands in this order. They are the same in PowerShell and in a Linux or macOS terminal. Allow 15 to 30 minutes, mostly waiting.

**1. Get the project.**

```bash
git clone https://github.com/akramnemri/odoo-search-lost-demand.git
cd odoo-search-lost-demand
```

**2. Install the tools and create the passwords.** The second command writes the file `.env`, with random passwords. It stays on your computer.

<!-- fresh-machine: Install the tools and create .env -->
```bash
uv sync
uv run shop env init
```

**3. Download the images** (about 2.3 GB, once; 2 to 5 minutes or more, depending on your connection).

<!-- fresh-machine: Download the images -->
```bash
docker compose pull --ignore-buildable
docker pull odoo:19.0-20261015
docker compose build odoo
```

**4. Start Elasticsearch, Kibana and Odoo, then create the shop** (about 3 minutes).

<!-- fresh-machine: Start and create the shop -->
```bash
uv run shop up
uv run shop db create
```

**5. Load the products.** The first command downloads the Amazon ESCI dataset (1.2 GB); the others choose about 20,000 products, put them
in Odoo and make them searchable. The import is the longest step: 5 to 15 minutes. It shows the time left.

<!-- fresh-machine: Load the products -->
```bash
uv run shop data fetch esci --yes
uv run shop data build-slice
uv run shop import catalog
uv run shop index rebuild
```

**6. Load the dashboards and check everything.**

<!-- fresh-machine: Load the dashboards and check -->
```bash
uv run shop kibana import
uv run shop doctor
```

A line marked FAIL is a problem, and it says how to fix it. Three warnings are normal here: `core.autocrlf`, `.odoo-src/` (only for
developers) and REES46 (a second dataset, only for the volume test). A fourth, `product changes waiting`, goes away by itself after a
few minutes. More help:
[`docs/setup/TROUBLESHOOTING.md`](docs/setup/TROUBLESHOOTING.md).

## Try it

| Page | Address | Login |
|---|---|---|
| Shop | <http://127.0.0.1:8069/shop> | none |
| Odoo back office | <http://127.0.0.1:8069/odoo> | `admin`, password `ODOO_ADMIN_LOGIN_PASSWORD` in `.env` |
| Kibana dashboards | <http://127.0.0.1:5601/app/dashboards>, then "0 · Overview" | `KIBANA_PERSONAL_USER` and `KIBANA_PERSONAL_PASSWORD` in `.env` |

1. In the shop, search for `headphnes`: the typing mistake does not matter.
2. Search for `qwxzvkjq`, a word that finds nothing, in a normal window and again in a private window: two different visitors are needed.
3. Wait three minutes, then open the back office: Purchase › Lost demand › Runs, and click "Run now".
4. Open Purchase › Lost demand › Customers asked for, and click the group "New": your search is there.

What is normal: the products have a grey picture and the site shows "Your Logo", because the project has no images. Prices, stock and
vendors are invented. The dashboards fill up as you use the shop; "Volume" stays empty without the REES46 dataset.

## Good to know

- `uv run shop status` shows the state, `uv run shop logs <service>` the logs, and `uv run shop down` stops everything and keeps the data.
- With 8 GB of memory: in step 2 use `uv run shop env init --profile lowmem`, in step 4 `uv run shop up --no-kibana`, and skip
  `uv run shop kibana import`.
- Step 5 rewrites two reports in `results/summary/`. Before a `git pull`, undo that with `git restore results/summary`.
- Simulated shoppers: [`loadtest/README.md`](loadtest/README.md).
- Development: `uv run pytest`, `uv run pre-commit install`, `uv run shop lint`. Pinned versions:
  [`docs/setup/VERSIONS.md`](docs/setup/VERSIONS.md); how the first computer was prepared: [`docs/setup/ENVIRONMENT.md`](docs/setup/ENVIRONMENT.md).
- The commands above are tested on a new machine by the workflow
  [`fresh-machine.yml`](.github/workflows/fresh-machine.yml), which reads them from this page.

## Repository layout

| Path | Content |
|---|---|
| `addons/website_sale_lost_demand/` | The Odoo module |
| `docker/`, `compose.yaml` | Docker images and the Compose stack |
| `elastic/`, `kibana/` | Index templates, pipelines and dashboards as code |
| `tools/shoptools/`, `tools/tests/` | The `shop` CLI and its tests |
| `loadtest/` | Locust virtual shoppers |
| `scripts/` | Bootstrap scripts |
| `data/`, `results/` | Datasets and run outputs (git-ignored, except instructions and summaries) |
| `docs/` | Architecture, decisions (ADRs), setup, evaluation, report |

The report, the slides, the two films and the raw results of the measurements are files of the
[release v1.0](https://github.com/akramnemri/odoo-search-lost-demand/releases/tag/v1.0).

## Data and attribution

Datasets are never committed. See [`data/README.md`](data/README.md).

- Amazon Shopping Queries Dataset (ESCI), Apache-2.0: <https://github.com/amazon-science/esci-data>
- eCommerce behavior data from multi category store (REES46), via Kaggle:
  <https://www.kaggle.com/datasets/mkechinov/ecommerce-behavior-data-from-multi-category-store> — used for academic
  analysis only, raw data never redistributed ([ADR-012](docs/decisions/ADR-012-datasets.md))

Prices, stock levels, categories and vendors added to ESCI products are **synthetic**.

## License

[LGPL-3.0-only](LICENSE) (the LGPL supplements the [GPL-3.0](COPYING)).
