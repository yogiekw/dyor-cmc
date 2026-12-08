# Sample provenance — READ BEFORE CITING

**Live samples (8 Dec 2026):** `usdc-live.md/.json` and
`jup-live.md/.json` are real output of `python3 dyor.py <mint>` run
with the campaign key. Holders, security, info and quotes endpoints
answered live; `GET /v1/dex/token` and `GET /v1/dex/token/pools` were
still returning HTTP 500 ("The system is busy, please try again
later!") that week, so the memos disclose that gap and backfill
price/market-cap/volume from the core CMC quotes endpoint. These are
the visible evidence of real API calls.

The older memos and data packs in this folder (`usdc.*`,
`runner-new-token.*`)
were generated on 5 Dec 2026 by `tests/test_fixtures.py` from fixture
responses. They are **not yet fully live API output**:

- The USDC holder-count, holder-list and security-scan portions of the
  fixtures are **real responses captured live on 5 Dec 2026** with the
  campaign key (9,871,507 holders; top-10 share 38.02%; Binance-sourced
  security checklist). Token/pools portions still use values modelled
  on CoinMarketCap's published documentation, mirroring the magnitudes
  the original DYOR observed live on CoinGecko.
- The runner-new-token sample uses invented values in the verified
  live key shapes.

Why the regeneration is still pending: during the gate test,
`GET /v1/dex/token` and `GET /v1/dex/token/pools` returned HTTP 500
("The system is busy, please try again later!") for every token tried —
keyed and keyless alike — while the holders and security endpoints
answered normally. As soon as those two endpoints recover, regenerate
these files from live calls (gate test in `SUBMISSION-CHECKLIST.md`)
so the samples become the "visible evidence of a real API call" the
hackathon requires, and delete this note.
