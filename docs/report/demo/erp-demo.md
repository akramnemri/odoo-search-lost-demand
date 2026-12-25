# ERP presentation — script, live demo, jury questions (exam 2026-12-26)

Speakers: Akram (**A**) and Khalil (**K**). Slides: about 5 min. Film: about 2 min. No live demo: the film is the demonstration. Every
figure cites its source file; read it from there on the day, never from memory. The
detection figures are those of campaign D3 (`results/summary/detection-hidden-test-traffic-1.md`).

## 1. Speaking script

The deck follows one example, a speaker that is out of stock, from the first customer request to the delivery. The same text is in the
speaker notes of each slide (PowerPoint: Presenter View).

Order: slides 1 to 7, then questions. The film is embedded in slide 5 and starts automatically.

### Slide 1 — Lost Demand (40 s, A)

> "Good morning. We are Akram Nemri and Khalil Kacem, and we are going to present our project, Lost Demand. Let
> us start with an example. A customer visits an online shop and wants to buy this speaker, but it is out of
> stock. The customer leaves without buying anything. No order and no invoice are created, so the company does
> not know that this customer was interested. This is what we call lost demand. The objective of our project is
> to detect this demand and to help the company respond to it in Odoo."

Source: illustration; product and synthetic price from the film recording.

### Slide 2 — Odoo does not record unmet customer demand (45 s, K)

> "Odoo creates a document for every normal operation: a sales order, a delivery order or a receipt. However,
> there are two situations in which no document is created. The first is when a customer search returns no
> result. The second is when a customer wants a product that is out of stock. To measure the first problem, we
> tested the standard Odoo search with 300 searches made by real shoppers. For 73 of them, almost one in four,
> the search returned no result. We therefore did two things: we improved the search, and we recorded the demand
> that is still not satisfied."

Source: `results/summary/ndcg-dev-both.md` (mode `http`, engine `odoo`: 73 queries with no result out of 300 dev queries; `juicy hoodie women` is one of them).

### Slide 3 — From customer activity to a delivery in Odoo (55 s, K)

> "This slide presents the complete process, using the same speaker as an example. Eight customers click on the
> product, and then it sells out. Every hour, our module analyses the activity of the customers. It creates a
> restocking proposal with a vendor and a quantity, here four units. When the buyer approves the proposal, Odoo
> creates a request for quotation. The buyer then confirms it, and it becomes a purchase order. Finally, the
> goods are received and the product can be sold again. The first two steps were developed in our module. The
> other steps use the standard Odoo process, and we did not modify the source code of Odoo."

Source: the film recording of 25 December (P00001, WH/IN/00001, 4 units, 8 simulated shoppers).

### Slide 4 — The buyer decides on every restocking proposal (60 s, A)

> "How does the module select a product? It calculates a demand score. A view counts one point, a click counts
> two points, and an addition to the cart counts five points. In this example, eight clicks give sixteen points.
> The minimum is fifteen points, from at least two different customers. The suggested quantity is also
> calculated with a simple rule. Here, it is the minimum quantity accepted by the vendor. The final decision
> always belongs to the buyer, who can approve the proposal, change the quantity, or reject it. After the
> approval, the document is still a draft, and the buyer must confirm it. If the shop does not sell the product,
> the search is added to a separate list named "Customers asked for". We will now show you the complete process
> in a short film."

Source: same recording; weights in `services/lost_demand.py`, frozen thresholds 15 points and 2 visitors, quantity rule in `services/restock.py`.

### Slide 5 — Demonstration film (2 min)

The film starts automatically when this slide appears. Wait until it ends, and then go to the next slide. If it
does not start, click on the image.

### Slide 6 — The system detected 52% of the hidden products (60 s, K)

> "We then evaluated the detection. We hid a set of products, as if the shop did not sell them. Fifty simulated
> customers used the shop for 45 minutes, without knowing which products were missing. The system detected 52
> percent of the hidden products. Our target was 80 percent, so it was not reached. On the other hand, 74
> percent of the searches reported by the system were correct. There are two main reasons for the products that
> were not detected. Many of them were searched only a few times during the test. In addition, customers often
> clicked on a similar product, so the system considered that the search was successful. The detection
> thresholds were fixed before the test, and we did not change them afterwards."

Source: `results/summary/detection-hidden-test-traffic-1.md` (campaign D3: 236 of 452, 67 of 90); target and method `docs/evaluation/protocol.md` §5.2–5.3.

### Slide 7 — Conclusion (50 s, A)

> "To conclude, the speaker is available again, and every step is now recorded in Odoo. We would like to
> highlight three points. First, the buyer remains in control, because no purchase order is confirmed without
> their decision. Second, we did not modify the source code of Odoo. If Elasticsearch stops, the shop uses the
> standard Odoo search. Third, one limitation remains. The search shows the available products first, so a
> product that is out of stock for a long time is difficult to find, and its demand is underestimated. This is
> an improvement that we propose for future work. Thank you for your attention. We are ready to answer your
> questions."

Source: sold-out limit `docs/report/kit/odoo-overrides.md`, Task 6.4a.

## 2. Live demo (not planned: backup only, if the jury asks for it)

### Before the exam (20 min, on mains power)

The demo runs the version of commit **`ea22b94`** with the demo database. Never run the campaign stack at the same time.

1. Stop the campaign stack. Check that the working copy is clean, then `git switch --detach ea22b94`.
2. `uv run shop up`, in a terminal where `COMPOSE_PROJECT_NAME` is **not** set. Wait until Odoo and Elasticsearch are healthy.
3. **Wake the synonyms.** This version can lose them when Elasticsearch restarts. In Odoo, signed in as administrator:
   *Website › Configuration › Search synonyms*. Add a harmless rule, or edit the note and the words of one rule, then save. Wait
   about a minute.
4. **Check it:** search `television` in the shop. With synonyms: 389 products. Without: 35
   (checked on the campaign stack, 25 December; not a reported result). If you see about 35, change a rule again.
5. **Warm up, for real:** just after a start, the first pages can take 20 s and Elasticsearch misses the 0.5 s limit, so Odoo's own search answers
   (seen on 25 December: `royal blue bedspreads` gave 0 products for the first minutes). Search `royal blue bedspreads`, `theottle cable` and
   `windex` again and again until they show 1,000, 768 and 1,000 products, twice in a row. Leave 30 seconds between tries if they do not:
   after three failures the shop does not ask Elasticsearch for 30 s. Do not restart anything afterwards.
6. **Check there is something to approve:** *Purchase › Lost demand › Restock proposals*. On 25 December there were four
   drafts (vendors 05, 13, 16, 17). Do not approve them in a rehearsal, or prepare a new one (see "Fallbacks").
7. Open the tabs: (A) shop, in a **private window, signed out**; (B) Restock proposals; (C) *Purchase › Lost demand › Customers asked
   for*. In this version a signed-in administrator can see "No results" in the shop.

This version still has the first thresholds (3, 5, 60 %, 10), not the frozen ones (2, 3, 50 %, 15). If the jury opens the
settings, say so: the demo was fixed before the freeze, so as not to change it before the exam.

### The clicks (about 3 min)

| # | Where | Click | Say |
|---|---|---|---|
| 1 | Tab A, shop | Search `royal blue bedspreads` | "Odoo's own search finds nothing for this one. Ours does." |
| 2 | Tab A | Search `theottle cable` | "A typing mistake still works." |
| 3 | Tab B | *Purchase › Lost demand › Restock proposals* (opens on "To decide", grouped by vendor) | "This is the buyer's list." |
| 4 | Tab B, vendor 13 | Show the columns *Add-to-cart attempts* (10) and *Suggested quantity* (20) | "10 tries in 7 days, so 20 for 14 days. That is the whole rule." |
| 5 | Same line | Tick the box on the left, then **Approve** (above the list) | "Now Odoo writes the draft for us." |
| 6 | The RFQ that opens (else *Purchase › Orders › Requests for Quotation*) | Show vendor, product, quantity and the source document *Lost demand* | "It is a draft. Nothing has been sent to the vendor." |
| 7 | RFQ | **Confirm Order** | "Only the buyer can turn it into an order." |
| 8 | Purchase order | **Receive**, then **Validate** on the receipt | "The goods arrive. From here it is standard Odoo." |
| 9 | Tab A | Search the first words of that product's name | "The product is in stock again, a second or so after the receipt." |
| 10 | Tab C | *Purchase › Lost demand › Customers asked for* › select a line › **Mark handled** | "And this is what we do not sell yet." |

Step 9: wait 2–3 seconds before searching (index update p95 1.33 s, `results/summary/freshness-products.md`). Steps 5–8 change the
demo database for good: they can be shown once per proposal.

### Fallbacks

| If | Then |
|---|---|
| No draft proposal is left | Before the exam: `uv run shop scenario full-loop --wait 1800`. It makes one real proposal and waits for the buyer. It adds real records to the demo database: decide together first. |
| The shop search says "No results" on step 1 | Search again once: Elasticsearch was slow and Odoo answered. This is the fallback: say it. |
| Elasticsearch does not start | Go straight to step 3. Proposals, RFQs and stock are in Odoo's own database and work without it. |
| *Receive* or *Validate* asks a question | Stop there: "this is Odoo's standard receipt", and go to step 10. |
| Odoo does not answer, or anything takes more than 20 s | Stop, play the film (keep it as a local file, open and paused), and continue with the questions. |

## 3. Likely questions

**1. Which parts of Odoo do you extend?**
Our module depends on `website_sale`, `website_sale_stock` and `purchase_stock` (`__manifest__.py`). We extend products and variants
(`product.template`, `product.product`), shop categories, stock (`stock.quant`), orders (`sale.order`), the settings, and the shop
and cart controllers. We add our own models: runs, signals, proposals, "customers asked for", synonyms, and two waiting lists
for data to send. We do not override `purchase.order`; we only create it through Odoo's own methods.

**2. Did you modify Odoo's code?**
No. Odoo's source is read-only for us. Everything is in one module, through inheritance. The full list, with Odoo's file and method and
what we add, is in `docs/report/kit/odoo-overrides.md`.

**3. How does the inheritance work? Give an example.**
`_inherit = "stock.quant"` adds our code to an existing Odoo model. In `models/stock_quant.py`, `_update_available_quantity` first calls
`super()`, so Odoo does its complete job; then we note that the product must be updated in the search. For screens we use view
inheritance. One place is different: in `controllers/main.py`, `_shop_lookup_products` answers in Odoo's place, and `super()`, Odoo's
own search, runs if Elasticsearch cannot answer.

**4. Who can do what?**
Buyers (Odoo's *Purchase / User* group) see the lists and can approve or dismiss. The *Shop manager* group, which we
added, can read them and start the job, but not approve through that role. Synonyms and settings are for administrators. It is in
`security/ir.model.access.csv`, and the buttons carry the same groups.

**5. Why only drafts? Why not order automatically?**
Because the demand can be wrong: tests, robots, or a fashion of one day. An order costs money. `action_approve` in
`models/lost_demand_proposal.py` creates a draft request for quotation or completes the draft that our module already made for that vendor. It never
confirms, and it never touches a draft that a buyer wrote by hand (ADR-010).

**6. How do you calculate the quantity?**
Add-to-cart attempts in the window × 14 days ÷ 7 days, rounded up, and at least the vendor's minimum, and at least 1
(`services/restock.py`, `suggested_quantity`). It is a rule of thumb, not a forecast: it ignores season, delivery time and
margin. The buyer can change it.

**7. What if the product has no vendor? Or the job runs again?**
No vendor: no proposal, because there is nobody to order from. It becomes a "customers asked for" entry. Job runs again: no second
proposal while one is open, and none for seven days after a dismissal (`_propose`).

**8. Why Elasticsearch, when Odoo already has PostgreSQL?**
PostgreSQL stays the reference for products, stock, prices and orders. Elasticsearch does two jobs better here: search with
typos, synonyms and ranking, and counting over many events. Elasticsearch gives the order of the results; Odoo decides
what may be shown, with its own rules (ADR-005). So an old index can give a poor order, but never show a forbidden product.

**9. What happens if Elasticsearch stops?**
The shop uses Odoo's own search. Each call has a 0.5 s limit; after three failures in a row we stop calling for 30 seconds
(`services/config.py`, `services/breaker.py`, ADR-006). Events wait in Odoo and are sent later. Sales, stock and purchases do not depend on it. The
detection itself does need Elasticsearch: that run is marked as failed, and the next one catches up.

**10. Why Odoo Community? What happens when you upgrade?**
Community is free and open source, and has all we need: shop, stock, purchase. We fixed one dated version of Odoo 19 to get the same result
each time (ADR-002). We did not test another version. Inheritance makes an upgrade easier, but not automatic: the riskiest
points are the shop controller methods, because Odoo changes website code between versions. We have automatic tests to
detect a break, and our list of overrides says what to check.

**11. What about personal data?**
Events hold a session code calculated with a secret key (HMAC), not a name, e-mail, IP address or Odoo user. E-mails and phone
numbers typed in the search box are masked (`services/events.py`, `hash_session` and `mask_query`). Normal orders in Odoo of
course keep the customer, as in any ERP.

**12. Is your data real?**
Partly. Products and search queries come from Amazon's public ESCI data set, with human relevance labels (ADR-012). Prices, stock,
categories and vendors are synthetic, and the shoppers are simulated. So we show that the system works; we do not claim any gain
in sales for a real shop.

**13. How did you choose the thresholds?**
We hid one set of products (development set) and ran a 45-minute campaign, D1. We tried 18 combinations fixed in advance and kept the best
balance (F1): 2 searches with no result; 3 unanswered searches, and half of the searches for that query. Then we froze
them (tag `m8-freeze`) and tested once on **other** products. On D1, recall was 0.642 and precision 0.528, below our target of
0.8 (`results/summary/detection-hidden-dev-traffic-1.md`). On the test set, recall is 0.522 (236 of 452) and precision 0.744 (67 of 90)
(`results/summary/detection-hidden-test-traffic-1.md`): the target is missed again. One threshold has no evidence:
the score of 15 for out-of-stock products. Only 2 of 1,828 such products got any demand in D1, so no value was better, and a
rule fixed in advance chose 15 (ADR-010).

**14. What are the weak points?**
The detection finds 52 % of the hidden products, not 80 %. Then, sold-out products: we show in-stock products first, so shoppers no longer find a product that has been sold out for long, and we stop
seeing its demand. It works for a product that sells out while people want it. A "notify me" button would help.
Second, some reports are false; typing mistakes were the largest group in D1. Third, the dashboards take more than 5 seconds to open (8 of 8,
`results/summary/dashboard-load.md`). Fourth, one laptop and simulated shoppers.

**15. What is left to do?**
The final search test on 700 queries never used so far, the other detection campaigns (a control with nothing hidden, other
shoppers), and the final speed runs. Then shop extras: suggestions while typing, filters, and a fuller "customers asked for" list
(`docs/ai/05_ROADMAP.md`, M8 and M9).

### If they go deeper

- **"Your search scores 0.532: is that what the shop shows?"** Not exactly. 0.532 is our tuned search without the stock rule. The shop adds
  "in stock first" and scores 0.467, against 0.325 for Odoo (`results/summary/ndcg-dev-both.md`). The labels ignore stock, so a
  sold-out exact match placed lower counts as a loss. It is a choice for the shop, and we measured its cost.
- **"Why not a cron in Odoo with SQL only?"** The job *is* an Odoo scheduled action, every hour (`data/ir_cron_data.xml`). It asks
  Elasticsearch for the counts and stores runs, signals and proposals as normal Odoo records.
- **"What if the job runs twice at the same time?"** Only one run at a time: it takes a lock in the database
  (`models/lost_demand_run.py`).
- **"How do sales create events?"** `sale.order.action_confirm` in `models/sale_order.py`: after `super()`, one event per product
  line of a website order, in the same transaction. If the confirmation is cancelled, so is the event.
