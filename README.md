# DYOR — Solana Token Due-Diligence Agent (CoinMarketCap Edition)

Paste a Solana token mint address; DYOR fetches the token's market, pool,
holder and security data from the **CoinMarketCap API**, runs it through a
**deterministic red-flag scoring engine**, and writes a short
due-diligence memo with a risk grade. **Every number in the memo is
templated from fetched data** — the narrative is assembled from templates
driven by the scoring output, so there is no path by which a figure can
be invented. That grounding is the product: retail users aping into
Solana tokens get raw numbers from scanners, but nobody writes the
verdict.

Built for the **"Build with CMC API" Hackathon Round 2** on DoraHacks
(track: **AI Agents and Automation**; submissions close 9 Dec 2026,
23:59 UTC).

## What is new here — the CoinMarketCap integration

DYOR originally shipped for a CoinGecko-data hackathon track: the same
scoring engine and memo writer, fed by the CoinGecko API. **The
CoinMarketCap integration in this repository is entirely new, built for
this hackathon** (per the rules: "Pre-existing projects are eligible
only if the CMC integration is new and clearly identified"):

- `dyor/client.py` — a new `CMCClient`: CMC envelope handling
  (`status`/`data`, `error_code` checks), `X-CMC_PRO_API_KEY` auth,
  credit accounting, and a keyless-Public-API fallback.
- `dyor/fetch.py` — a new data-pack assembly written against CMC's DEX
  endpoints (token, pools, holders, security) plus the core
  info/quotes endpoints. Holder concentration is computed client-side
  from the holder list; signals CMC does not expose (pool creation
  timestamps, per-pool buy/sell counts) are recorded as *unavailable*
  and disclosed in every memo instead of being silently dropped.
- `dyor/scoring.py` / `dyor/memo.py` — carried over, with the
  GeckoTerminal-score rules replaced by rules over CMC's security scan
  (vendor risk score, blacklist/pause powers, trading tax), and all
  source labels/attribution switched to CoinMarketCap.

## Quick start

```bash
pip install -r requirements.txt

# Recommended: your own CoinMarketCap key (hackathon campaign key —
# free account, upgraded to Startup tier for the event; see .env.example):
export CMC_API_KEY=...        # never commit this
python3 dyor.py EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v

# Without a key it still runs, on CoinMarketCap's keyless Public API
# (same endpoints, much tighter anonymous rate limits):
python3 dyor.py JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN

# Options:
python3 dyor.py <mint> --save memo.md --json pack.json

# Offline self-test against documentation-based fixtures:
python3 tests/test_fixtures.py
```

Sample outputs are in [`samples/`](samples/): `usdc-live.*` and
`jup-live.*` are **real live output** captured 8 Dec 2026 with the
campaign key (holders, security, info and quotes endpoints answering;
the DEX token/pools endpoints were returning HTTP 500 that week, which
the memos disclose in their data-gap section — DYOR degrades honestly
instead of failing). The older fixture samples and their provenance
are documented in `samples/FIXTURE-NOTE.md`.

## How it works

```
mint address
  → dyor/fetch.py     data pack: token, pools, holders, security, listing
  → dyor/scoring.py   deterministic rules → flags, positives, risk score
  → dyor/memo.py      MemoWriter interface → templated Markdown memo
  → dyor.py           CLI front-end; the Telegram bot calls the same
                      pipeline through build_report()
```

### Deterministic red-flag scoring

The scoring engine (`dyor/scoring.py`) is a fixed rule set — no model, no
randomness, no learned weights. The same data pack always produces the
same score. Each rule fires only when its inputs are present in the data
pack; a rule whose inputs are missing simply does not fire, and the memo
says so. Every fired rule contributes fixed points by severity
(critical 30, high 20, medium 10, low 5), summed and capped into a 0–100
risk score mapped to a grade: 0–19 LOW, 20–39 MODERATE, 40–59 HIGH,
60+ EXTREME. Each flag carries the exact fetched figures behind it, so
the memo shows its working.

Rules cover: holder concentration (top-10/25/50/100 share computed from
the holder list, largest wallet), holder count, absolute liquidity and
liquidity/FDV ratio, market age (earliest pool creation when CMC
reports it, else CMC's `date_added` tracking start — the memo labels
which), 24h volume level and volume/FDV churn, 24h price-move size,
mint authority and honeypot status from the security scan, the scan's
own risk score, blacklist/pause powers, high trading tax, and unlocked
liquidity. Context is applied where the data justifies it — e.g. for
fiat-backed stablecoins (detected via CMC tags), issuer mint authority
is scored as the regulatory design it is, not as a rug switch; for
established tokens the memo notes that top-holder figures include
exchange/treasury wallets the API does not label.

## How CoinMarketCap API is used

CoinMarketCap is this edition's **only** data source — remove it and the
agent has no inputs. Endpoints used (all on `pro-api.coinmarketcap.com`):

| Endpoint | What DYOR takes from it |
|---|---|
| `GET /v1/dex/token` | Price, FDV, market cap, 24h volume, % changes, supply, `date_added` (market-age proxy) |
| `GET /v1/dex/token/pools` | Per-pool liquidity, volume, DEX — total liquidity is summed from pools |
| `GET /v1/dex/holders/count` | Total holder count |
| `POST /v1/dex/holders/list` | Top holder rows → top-10/25/50/100 concentration computed client-side; largest-wallet check |
| `GET /v1/dex/security/detail` | Ownership powers (mint/pause/blacklist/fees), honeypot + tax flags, liquidity lock, vendor risk score, holder-analysis fallback |
| `GET /v2/cryptocurrency/info` | For CMC-listed tokens: description, website/socials, tags (drives the stablecoin context rule) |
| `GET /v3/cryptocurrency/quotes/latest` | For CMC-listed tokens: `cmc_rank` |

Key handling: set `CMC_API_KEY` (your own key, issued through the
campaign signup). With no key, the client falls back to CoinMarketCap's
**keyless Public API** — the same endpoint paths under
`/public-api`, with tight anonymous rate limits. Keys are read from the
environment (or the operator's credential store) and are never stored
in this repository. DEX calls bill one flat credit each; one report
costs ~5–7 credits.

### What the API made possible — and where it got in the way

*(This is also the feedback note the hackathon asks every submission
for.)*

Made possible: one API covers the whole due-diligence stack — DEX
market data, holder concentration, and a security scan — across chains,
with the holder and security endpoints available even on the free
Basic tier and in the keyless subset. The security scan's
`holder_analysis` is a genuinely useful fallback when a holder list is
unavailable.

Got in the way: (1) the security scan is EVM-oriented — for Solana
mints its fields can be entirely null with no signal distinguishing
"checked and clean" from "not covered", so the memo must treat an
all-null record as *unknown*, not *safe*; (2) pools expose no creation
timestamp, so market age falls back to `date_added` (when CMC started
tracking), a coarser proxy that understates age for tokens that traded
before listing; (3) there are no per-pool buy/sell counts (only a raw
swap list), so the sell-pressure check from the CoinGecko edition
cannot run here; (4) the holder endpoints take `platform`/`tokenAddress`
while the token endpoints take `network_slug`/`contract_address` — the
inconsistent parameter naming cost real integration time, and the
holder endpoints' response bodies are the least documented part of the
reference.

## How Solana is used

Solana is the subject of every report, not a bolt-on:

- The input **is a Solana mint address** (base58-validated).
- All DEX data is Solana data served by CoinMarketCap with network
  `solana`: Solana DEX pools (Raydium, Orca, Meteora, Pump.fun…), their
  liquidity, and Solana token holder distribution.
- The risk model is Solana-specific: SPL mint authority status,
  Pump.fun-style launch patterns (minutes-old tokens, thin bonding-curve
  liquidity), and Solana DEX liquidity depth.

## Honest limits

The memo has a "What this report cannot tell you" section for a reason:
CoinMarketCap data does not include contract audits, team identity or
vesting schedules; the security scan's Solana coverage is partial and
its gaps are disclosed per-report rather than papered over; unlisted
tokens (the newest Pump.fun launches) may not be indexed by CMC at all
yet, in which case DYOR says so instead of guessing.

## Layout

```
dyor.py            CLI entry point (+ build_report() for other front-ends)
telegram_bot.py    Telegram front-end (long polling, same pipeline)
dyor/client.py     CoinMarketCap client (NEW for this hackathon)
dyor/fetch.py      data-pack assembly for one mint (NEW)
dyor/scoring.py    deterministic red-flag scoring engine
dyor/memo.py       MemoWriter interface + template writer
dyor/tgclient.py   Telegram Bot API client (token via operator connection)
tests/             fixture-driven end-to-end test + fixture provenance
samples/           sample memos + data packs (see FIXTURE-NOTE.md)
```

## Telegram bot

`telegram_bot.py` long-polls the Telegram Bot API and answers any
message containing a base58 mint address with the same pipeline as the
CLI (`build_report()` → fetch → score → templated memo), split into
≤3,900-character chunks. `/start` and `/help` return usage instructions.
The bot token is never stored in this repo; it lives in the operator's
registered connection and is reached through a credential surrogate at
request time. (Deployment of this CMC edition as a service is a
post-build step — see `SUBMISSION-CHECKLIST.md`.)

---

Data by CoinMarketCap API. DYOR produces due-diligence summaries, not financial advice.
