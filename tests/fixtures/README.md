# Fixture provenance

These fixtures drive `tests/test_fixtures.py`. They began as shapes
modelled on CoinMarketCap's published API documentation; the gate test
of 5 Dec 2026 (campaign key live in the vault) then replaced the
holders + security fixtures with **real captured live responses** and
corrected the parsers to match. Per endpoint:

- `usdc/holders_count.json`, `usdc/holders_list.json`,
  `usdc/security.json` — **captured live 5 Dec 2026** from the real
  USDC mint with the campaign key. Live shapes: count =
  `{platformId, count (string), tokenAddress}`; list rows carry
  `walletAddress / balance / percent / publicName` (100 rows);
  security = a one-element list holding a vendor checklist record
  (`securityLevel`, `extra{buyTax, sellTax, source}`, `securityItems[]`
  with `riskCode/isHit`, `solanaDisplay`). The security endpoint takes
  `platformName` + `address` — NOT `network_slug` + `contract_address`
  (that spelling returns HTTP 400; confirmed against CMC's own academy
  guides and live calls).
- `newtoken/holders_*` — invented values (3 holders, 62/21.5/16.5%) in
  the verified live key shapes. `newtoken/security.json` is
  `data: []` — the no-record shape, kept to exercise the degradation
  path. (The real demo Pump.fun mint actually returns a W3W-sourced
  record live; `[]` models a token the vendors have not scanned.)
- `dex_token.json`, `dex_pools.json` — still field names from the
  official API reference. **Not yet captured live**: during the gate
  test both endpoints returned HTTP 500 ("The system is busy, please
  try again later!") for every token tried, keyed and keyless alike,
  while holders/security answered normally. Recapture when they
  recover.
- `info.json`, `quotes.json` — the standard keyed-by-asset-id shapes
  of `/v2/cryptocurrency/info` and `/v3/cryptocurrency/quotes/latest`.

Values in the invented fixtures mirror the magnitudes the original
DYOR observed live on CoinGecko, so scoring behaviour is
representative; the USDC holder/security values are now real.
