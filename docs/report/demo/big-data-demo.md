# Big Data demo — script, narration, shot list (exam 2026-12-19)

Target length: about 9 minutes of video. Big Data in front, the ERP in support. Every figure cites its source file;
read it from there on the day, never from memory.

## Before recording (10 min)

1. Close other apps; mlops-lab containers stopped. From `odoo-search-lost-demand`: `uv run shop doctor` (all OK).
2. Browser tabs, signed in, zoom 110 %: (A) shop `http://127.0.0.1:8069/shop`; (B) Kibana dashboard 0;
   (C) Kibana Discover on the events data view; (D) Odoo back office, the restock proposals / "customers asked for" list.
3. Kibana time picker on every dashboard: **Last 30 days** for the tour, **Last 15 minutes** + auto-refresh 5 s for the live scenes.
4. Open a dashboard once before recording: the first Kibana load after a restart is slower
   (`results/summary/dashboard-load-30d.md`).
5. Two terminals in the repository folder, commands typed but not run (scenes 5 and 7).

## Scenes

| # | Time | Screen | Action | Narration (spoken) |
|---|---|---|---|---|
| 1 | 0:00–0:30 | Title slide | — | "When a shopper searches and finds nothing, or only sold-out items, they leave. That lost demand never reaches the ERP. We capture it as Big Data and turn it into restocking decisions." |
| 2 | 0:30–1:15 | Architecture slide | Point along the arrows | "Odoo 19 shop. Search runs on Elasticsearch. Every search, click, add-to-cart and purchase becomes an event in an Elasticsearch data stream. Kibana shows it live. A job turns lost demand into restock proposals back in Odoo. One laptop, one Docker Compose command, free Elastic license." |
| 3 | 1:15–2:15 | Tab A, shop | Search `royal blue bedspreads`, then `theottle cable`, then `windex` | "Odoo's own search finds nothing here; Elasticsearch finds it. A typo still works. Sold-out items come after in-stock ones." |
| 4 | 2:15–3:00 | Tab C, Discover | Filter last 15 min, open the newest `search` event | "Each search became an event: anonymous session, query, number of results, traffic type. No personal data." |
| 5 | 3:00–4:30 | Terminal 1, then tab B dashboard 1 | `uv run python local/demo/demo_traffic.py --minutes 10 --workers 3` | "These are virtual shoppers using the real shop over HTTP. Their events are tagged as virtual, so they stay apart from real ones. Watch the dashboard fill in real time." |
| 6 | 4:30–6:30 | Dashboards 0, 3, 4, 5, 2 (time picker: last 30 days) | About 20 s each | 0: "the overview"; 3: "what people search for"; 4: "searches with zero results, the core of lost demand"; 5: "demand by category"; 2: "from search to purchase". |
| 7 | 6:30–7:45 | Terminal 2, then dashboard 7 | `uv run shop replay --from 2019-10-09T10:00 --to 2019-10-09T10:30 --speed 60` | "Volume: we replayed the public REES46 e-commerce log: more than ten million events (figure: `results/summary/rees46-volume.md`). Here a short live replay: half an hour of 2019, about forty thousand events, in under two minutes." |
| 8 | 7:45–8:30 | Results slide | — | Quality: NDCG@10 dev set, Odoo vs Elasticsearch plain vs tuned (`results/summary/ndcg-dev-both.md`), "dev set; the hidden test set is kept for the final campaign". Speed: dashboard load times and the 50-shopper load reading (`results/summary/dashboard-load-30d.md`), "informal, one laptop; Demand by category, Search performance and Volume are over our 5-second target with Kibana's start-up counted". |
| 9 | 8:30–8:50 | Tab D, Odoo back office | Open the restock proposals / "customers asked for" list | "And here the data lands: lost demand becomes a restock proposal the shop owner can act on in the ERP." |
| 10 | 8:50–9:10 | Closing slide | — | "Limits: one laptop, synthetic prices and stock, simulated shoppers. Next: the final measurement campaign on the hidden test set." |

Optional (only if time allows, 30 s, after scene 3): resilience. `docker compose stop elasticsearch`, search
`windex` (Odoo's own results, no error page), `docker compose start elasticsearch` (Elasticsearch results return in
about 1–2 minutes).

Scene 7 note: events already stored are refused as duplicates (409), so a window replays only once. Rehearse with
another half hour (e.g. `--from 2019-10-09T08:00 --to 2019-10-09T08:30`) and keep 10:00–10:30 for the recording.
Each window adds new events (Oct 9 was not replayed yet); nothing stored is changed.
Rehearsal 2026-12-18 (08:00–08:30, run `replay-20261217T233416Z`): 39,593 events stored in 88 s, not 30 s: the
replay first reads past the 10.6M rows already sent (about 40 s at a trickle), then catches up at ~2,700–4,500
events/s. On camera: start the command, cut away (or narrate the architecture) for ~45 s, then show dashboard 7 on
"Last 15 minutes" with auto-refresh; say "half an hour of 2019 in about a minute and a half".

## Fallbacks if something fails live

- Dashboard slow or empty: switch time picker to "Last 30 days"; if still empty, use the pre-recorded clip/screenshot.
- `demo_traffic.py` errors: run `uv run python local/demo/demo_traffic.py --smoke` once, then retry; else show dashboard 1 on Last 30 days.
- Replay refuses or stalls: Ctrl+C, show dashboard 7 on Last 30 days (the 10.2M events are already stored).
- Shop search falls back to Odoo (Elasticsearch restarting): wait 1–2 minutes, the breaker cools down in 30 s.

## Shot list (record separately, edit together)

1. Title + architecture slides (static, 1:15).
2. Shop searches, 3 queries (screen, 1 min).
3. Discover, one event expanded (45 s).
4. Terminal 1 start + dashboard 1 filling (1:30), keep the clip of the shoppers running for b-roll.
5. Dashboard tour 0, 3, 4, 5, 2 on 30 days (2 min, one take per dashboard).
6. Terminal 2 replay + dashboard 7 (1:15).
7. Results slide (static, 45 s).
8. Odoo restock list (20 s). 9. Closing slide (20 s).

Spare shots: dashboard 6 (search performance); the resilience scene; a Kibana Dev Tools `GET _cat/indices` view of store size.
