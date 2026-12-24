# Lost Demand — film text (draft for Akram and Khalil to edit)

About 3 minutes, no voice, music from Canva's library. Edit any line in **On screen** freely: shorter is better
(max ~8 words a card, ~2 s reading time each). **Notes for the room** are for you to read and expand on, live.

Visual grammar: navy title cards (Space Grotesk), real UI between them, slow push-ins. On the dashboards a
"spotlight": the screen dims except one panel, a small label slides in beside it, then the light moves to the next
panel. Honesty cards are small amber chips in a corner, only while the issue is on screen.

| # | Time | Picture | On screen (edit me) | Notes for the room |
|---|---|---|---|---|
| 1 | 0:00 | Navy, text types in | “Shop search tells you what a client wants.” → “Unfortunately, the shop often fails to read it.” | The idea: search logs are free market research the ERP throws away. |
| 2 | 0:10 | Shop, typing `royal blue bedspreads` | “A shopper searches.” | Odoo’s own search finds nothing here; ours, on Elasticsearch, does. |
| 3 | 0:20 | Typing `theottle cable` | “Even with a typo.” | Typo tolerance, tuned on the dev queries only. |
| 4 | 0:28 | Kibana Discover, zoom onto the event | “Here, that search turns into an event.” → “We use random session ids, never names or IPs.” | Events go to an outbox first, so logging never slows the page. |
| 5 | 0:42 | Dashboard 1, panels build in; then sped up as shoppers arrive | “Now, dozens of them.” · chip: “Simulated shoppers · tagged virtual” | Locust-style shoppers replaying real Amazon (ESCI) queries over HTTP. Tagged, so never mixed with real ones. |
| 6 | 1:05 | Spotlight tour of dashboard 1: sessions → searches → live feed | Labels: “Who is here” · “What they ask for” · “As it happens” | Auto-refresh every 5 s; sped up 4× in the film. |
| 7 | 1:20 | Dashboard 4, spotlight on the zero-result table | “What they asked for — and didn’t find.” | This table is the lost demand: queries with no result, ranked. |
| 8 | 1:32 | Dashboard 5 loading, then spotlight on the categories | “Where demand is missed.” · chip while it loads: “30-day view · 5–7 s on one laptop” | Our target is 5 s. Heavy views miss it on a 16 GB laptop with Kibana’s start-up counted. |
| 9 | 1:45 | Terminal: the replay command; cut to dashboard 7, counter climbing | “Now, let’s turn up the volume.” → big numbers: “10.2 M events” · “1,904 per second” · “326 bytes each” · chip: “Sped up · the replay first skips rows already sent” | Public REES46 log, Oct 2019, replayed into the same stream. Duplicates are refused, so nothing is counted twice. |
| 10 | 2:10 | Animated bars (card) | “Better answers.” Odoo 0.325 → Elasticsearch 0.532 · small: “NDCG@10 · 300 dev queries” · “73 → 2 searches with no result” | NDCG@10 scores the top 10 results against human labels. Dev set: the hidden test set is kept for the final run. |
| 11 | 2:25 | Odoo back office: restock proposals / “customers asked for” | “Finally, it reaches the ERP side.” | The lost-demand job turns events into restock proposals the owner can accept. |
| 12 | 2:40 | Navy end card | “Lost Demand” · “Akram Nemri · Khalil Kacem” · “ERP + Big Data · 2026” | — |

Open points for you: the wording of cards 1 and 11; whether to keep the stock-rule chip (its score is lower on
purpose: sold-out items go after in-stock ones) — currently left out of the film, covered in the room.

## Final cut (rendered 2026-12-18) — `film/lost-demand-film.mp4`, 2:48, 1920×1080, 30 fps, with music: "Minimal Technology" by NastelBom (Pixabay, free under the Pixabay Content License), looped to length

All scene cuts sit on a 100 BPM grid (one beat = 0.6 s). In Canva, pick a calm track at about 100 BPM and let it
start on frame 0; fade it out over the last 9 s (the outro).

| Time | Scene | What to say in the room if asked |
|---|---|---|
| 0:00 | Intro: “Lost Demand” builds in, dots stream toward it | The dots stand for events flowing in; pure decoration. |
| 0:05 | Cold open (your two lines) | — |
| 0:11 | Shop search, push-in on the 1,000 results | Results are capped at 1,000 by design. |
| 0:20 | Typo search | Typo tolerance is part of the tuned engine. |
| 0:28 | 12 real dev queries: Odoo 0 of 12, then the wall flips to Elasticsearch 12 of 12 | Chosen from the dev queries Odoo’s own search answers with nothing (73 of 300); run through the shop with the evaluation switch, so tagged `eval`, not shopper traffic. |
| 0:47 | The event in Discover, spotlight on query, engine, 107 ms, session id | The session id is an HMAC of the Odoo session: random-looking, not reversible to a person. |
| 0:57 | Live dashboard 1 (dashboards shown at 0.75× pace), 6× faster footage, spotlights; then the chart tooltip | Simulated shoppers, tagged `virtual`. |
| 1:19 | Dashboard 4: zero-result share, then the ranked table | Some top rows are keyboard-mash queries from the shopper model (check before claiming why). |
| 1:37 | Dashboard 5 loading (chip: 5–7 s, target 5 s), tooltip, out-of-stock table | The honest miss: heavy 30-day views on one laptop. |
| 1:53 | Volume: live replay 7× faster, then 10.2 M · 1,904/s · 326 B | Source: results/summary/rees46-volume.md. |
| 2:14 | NDCG@10 bars, 73 → 2 searches with no result | Dev set; the hidden test set is kept for the final run. |
| 2:26 | Odoo: restock proposals, “customers asked for” | Proposals are drafts the owner accepts or ignores. |
| 2:39 | Outro, names fade out | — |
