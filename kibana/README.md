# Kibana saved objects

Data views and dashboards as NDJSON, restored with `uv run shop kibana import` (objects with the same id in Kibana
are replaced: the repository wins).

- `data-views.ndjson` — data view "Shop events" on the stream `shop-events` only (Task 4.1); test streams stay out
- `dashboards.ndjson` — dashboards 1–6 of `04` §10 and the saved Discover session "Latest searches" they use
  (Task 4.5): exported by Kibana (`POST /api/saved_objects/_export`, volatile fields such as `updated_at` removed,
  keys sorted). Every dashboard keeps the filter `source: shop and not traffic: (eval or probe)`, auto-refresh 5 s
  and its own time range (15 min for dashboard 1, 7 days for the others)

Data views are imported first: Kibana refuses a dashboard whose data view is missing. `--space <id>` imports into
another existing space (clean import test). In another space Kibana gives the objects new ids (`originId` keeps
ours), because ids must be unique across spaces; references follow.

To change a dashboard: edit it in Kibana, save, export it again with the same ids, review the diff. Panels count
only indexed fields (no runtime fields).
