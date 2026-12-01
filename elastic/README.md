# Elasticsearch as code

Index templates, mappings, analyzers, ingest pipelines, ILM policies and the synonyms seed, as JSON files
applied by `es-setup` or the module. Nothing kept only in Kibana Dev Tools.

- product index (Task 3.1): kept **in the module**, `addons/website_sale_lost_demand/elastic/products/`
  (settings and analyzers, mapping, synonyms seed), because the Odoo container mounts only `addons/` and the
  module builds the index itself (`uv run shop index rebuild` or the button in Website settings)
- `events/` — event data stream `shop-events` (Task 4.1), applied by `es-setup` at every `docker compose up`:
  - `ilm-policy.json` → `shop-events-policy` (new backing index at 10 GB or 90 days, nothing is deleted)
  - `ingest-pipeline.json` → `shop-events-ingest` (final pipeline: sets `event.ingested`, refuses bad events)
  - `index-template.json` → `shop-events-template` (strict mapping of `docs/ai/04` §7)

  Changing a field: edit the JSON and `docs/ai/04` §7 together (a test compares them), raise both
  `definition_version`s, run `docker compose up -d es-setup`. The stream uses the new mapping from its next rollover;
  the doctor warns until then. Check the rules on the running cluster with `uv run shop test events` (throwaway
  streams).
