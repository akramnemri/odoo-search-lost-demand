# Kibana saved objects

Data views, dashboards and the Canvas wall screen as NDJSON, restored with `uv run shop kibana import` (objects
with the same id in Kibana are replaced: the repository wins).

- `data-views.ndjson` — data view "Shop events" on the stream `shop-events` only (Task 4.1); test streams stay out
- `dashboards.ndjson` — **generated, do not edit by hand** (Task 4.8): `uv run shop kibana build` writes it from
  `tools/shoptools/kibana_dashboards.py` (dashboards), `kibana_lens.py` (panel building blocks) and
  `kibana_canvas.py` (wall screen). It holds:
  - dashboards "0 · Overview" (headline tiles, bullet gauges against display targets, the ordered Vega funnel
    and the key panels of 1–6 in collapsible sections) and 1–6 of `04` §10, each with the same tab bar (links
    panel; keeps time range and filters), short titles with the details in each panel's ⓘ description, one
    colour per event type and traffic type, the filter `source: shop and not traffic: (eval or probe)`, auto-refresh 5 s and its own time
    range (15 min for dashboard 1, 7 days for the others);
  - dashboard "7 · Volume" (Task 7.4, `04` §10): REES46 replay events only (filter `source: rees46`): replayed
    events by type over time (Kibana's automatic interval: the replay compresses 2019 by its speed), the stored
    total, the top 10 categories; last 30 days, auto-refresh 30 s. The tab bar's links between it and 0–6 keep
    the time range but not the filters (each side's filter would empty the other);
  - the saved Discover session "Latest searches" (Task 4.5);
  - the Canvas workpad "Shop live — wall screen" (1920 × 1080, last 24 hours, ES|QL).

Data views are imported first: Kibana refuses a dashboard whose data view is missing. `--space <id>` imports into
another existing space (clean import test; a missing space is refused: Kibana would import into it anyway). In another space Kibana gives the objects new ids (`originId` keeps
ours), because ids must be unique across spaces; references (tab bar included) follow.

To change a dashboard: edit the Python, run `uv run shop kibana build`, then `uv run shop kibana import`, check
it in Kibana, and commit the code and the regenerated file together. `uv run shop kibana build --check` (and the
pytest run, in CI too) fails when the file differs from what the code builds. A dashboard edited in Kibana is
overwritten by the next import: carry the change into the code. Panels count only indexed fields (no runtime
fields).
