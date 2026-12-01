# Kibana saved objects

Data views and dashboards as NDJSON, restored with `uv run shop kibana import` (objects with the same id in Kibana
are replaced: the repository wins).

- `data-views.ndjson` — data view "Shop events" on the stream `shop-events` only (Task 4.1); test streams stay out
- dashboards — Task 4.5
