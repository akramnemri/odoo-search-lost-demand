# M3 checkpoint — demo script "search works"

About 12 minutes, on the laptop, in the repository folder (PowerShell). All numbers live in `results/summary/`;
this script points to them and repeats none. Catalog text is Amazon ESCI; prices, stock, categories and vendors are
**synthetic**. Dev-set results are tuning results, not reported results (the test set is run once, Task 8.2).

## Before

```powershell
uv run shop up
```

```powershell
uv run shop doctor
```

Expected: 0 FAIL. Open `http://127.0.0.1:8069/shop` in the browser. Paste this helper once (the load-test key is read
from `.env` and never printed; engines: `odoo`, `es_plain`, `es_tuned`, `es_tuned_stock` = the shop's default):

```powershell
function Show-ShopSearch([string]$Query, [string]$Engine = 'es_tuned_stock') {
  $key = (Get-Content .env | Where-Object { $_ -like 'LOAD_TEST_KEY=*' }) -replace '^LOAD_TEST_KEY=', ''
  $url = 'http://127.0.0.1:8069/shop?search=' + [uri]::EscapeDataString($Query)
  $page = Invoke-WebRequest $url -UseBasicParsing -Headers @{ 'X-Lost-Demand-Key' = $key; 'X-Lost-Demand-Engine' = $Engine }
  $names = [regex]::Matches($page.Content, 'class="oe_product_cart[^"]*"[^>]*aria-label="([^"]+)"') | Select-Object -First 5 |
    ForEach-Object { $n = [System.Net.WebUtility]::HtmlDecode($_.Groups[1].Value); $n.Substring(0, [Math]::Min(60, $n.Length)) }
  [pscustomobject]@{ Query = $Query; Engine = $page.Headers['X-Lost-Demand-Engine-Used']; Products = ($names -join "`n") }
}
```

## 1. Typo (FR2)

```powershell
Show-ShopSearch 'theottle cable' 'odoo' | Format-List
```

```powershell
Show-ShopSearch 'theottle cable' | Format-List
```

Expected: Odoo's own search shows no product; the shop's search shows throttle cables first.

## 2. Synonym (FR2)

Browser, signed in as administrator: **Website › Configuration › Search synonyms** (`television` = `tv`).

```powershell
Show-ShopSearch 'television stand' | Format-List
```

Expected: names with the typed words ("Television Stand") come first, then TV stands whose names say only "TV".

## 3. In stock first (FR3)

```powershell
Show-ShopSearch 'b2 audio 6.5 speakers' 'es_tuned' | Format-List
```

```powershell
Show-ShopSearch 'b2 audio 6.5 speakers' | Format-List
```

Expected: the first list starts with a sold-out product (synthetic stock); in the second (the shop's default) in-stock
products come first and the sold-out one comes after all of them.

## 4. A product change within a minute (FR1)

```powershell
uv run shop probe products --count 5
```

Expected: 5 of 5 visible well under 60 s; each change is undone. The run rewrites the committed table, so restore it:

```powershell
git checkout -- results/summary/freshness-products.md
```

The committed record is `results/summary/freshness-products.md`.

## 5. Fallback (the shop never breaks)

```powershell
docker compose stop elasticsearch
```

```powershell
Show-ShopSearch 'windex' | Format-List
```

Expected: engine `odoo_fallback`, products shown, no error page.

```powershell
docker compose start elasticsearch
```

The same search shows engine `es_tuned_stock` again after about 30 s to more than 3 minutes (measured 2026-11-29: about
30 s, 70 s and over 180 s): run it again until it does. While Elasticsearch is cold a retry can miss the 0.5 s deadline
and reopen the circuit breaker (known limit, not fixed).

## 6. NDCG on the dev queries

Open `results/summary/ndcg-dev-both.md`: Odoo's own search, Elasticsearch out of the box, and the tuned search, through
the real shop page. The shop's default costs relevance because ESCI labels ignore stock (FR3 is a product decision).

## If something fails

`uv run shop doctor` names the cause; `uv run shop status` shows the containers. Elasticsearch can take more than
3 minutes after a start (section 5). The backup for a live failure is the fallback itself: the shop keeps answering.
