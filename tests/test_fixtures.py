#!/usr/bin/env python3
"""Fixture-driven end-to-end test for the DYOR CoinMarketCap port.

No campaign API key was available when this port was built, and
CoinMarketCap's keyless anonymous tier was already exhausted from this
network (error 1022), so the pipeline is exercised here against fixture
responses modelled on the response shapes published in CoinMarketCap's
official API reference (Dec 2026) — see fixtures/README.md for which
shapes are documented verbatim and which are assumed.

The harness injects a fake transport into CMCClient, runs the full
fetch -> score -> memo pipeline for two cases (an established listed
stablecoin and a minutes-old unlisted Pump.fun-style token), asserts
the scoring behaviour, and writes the resulting memos + data packs to
samples/ so they can be eyeballed (and later diffed against the live
regeneration).

Run:  python3 tests/test_fixtures.py
Exit code 0 = all assertions passed.
"""

from __future__ import annotations

import json
import json as _json  # alias: FakeSession.request's `json` parameter shadows the module
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dyor.client import CMCClient  # noqa: E402
from dyor.fetch import fetch_token_pack  # noqa: E402
from dyor.memo import TemplateMemoWriter  # noqa: E402
from dyor.scoring import score_token  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"

ROUTES = {
    "/v1/dex/token": "dex_token.json",
    "/v1/dex/token/pools": "dex_pools.json",
    "/v1/dex/holders/count": "holders_count.json",
    "/v1/dex/holders/list": "holders_list.json",
    "/v1/dex/security/detail": "security.json",
    "/v2/cryptocurrency/info": "info.json",
    "/v3/cryptocurrency/quotes/latest": "quotes.json",
}


class FakeResponse:
    def __init__(self, payload: dict):
        self.status_code = 200
        self.headers: dict = {}
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class FakeSession:
    """Minimal stand-in for requests.Session, keyed by URL path."""

    def __init__(self, case_dir: Path):
        self.case_dir = case_dir
        self.headers: dict = {}
        self.calls: list[str] = []

    def request(self, method, url, params=None, json=None, timeout=None):
        path = "/" + url.split("pro-api.coinmarketcap.com", 1)[1].lstrip("/")
        # strip the keyed/keyless base prefix segment if present
        for prefix in ("/public-api",):
            if path.startswith(prefix):
                path = path[len(prefix):]
        self.calls.append(f"{method} {path}")
        fixture = ROUTES.get(path)
        if fixture is None:
            raise AssertionError(f"unexpected API path requested: {path}")
        payload = _json.loads((self.case_dir / fixture).read_text())
        return FakeResponse(payload)


FAILURES: list[str] = []


def check(cond: bool, label: str) -> None:
    print(("  PASS " if cond else "  FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def run_case(case: str, mint: str) -> tuple[dict, object, str]:
    session = FakeSession(FIXTURES / case)
    client = CMCClient(api_key="fixture-key", session=session, min_interval=0)
    pack = fetch_token_pack(client, mint)
    score = score_token(pack)
    memo = TemplateMemoWriter().write(pack, score)
    return pack, score, memo


def main() -> int:
    samples = ROOT / "samples"
    samples.mkdir(exist_ok=True)

    print("Case 1: established, CMC-listed stablecoin (USDC fixture)")
    pack, score, memo = run_case("usdc", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v")
    codes = {f.code: f for f in score.flags}
    pos = {p.code for p in score.positives}
    check(pack["info"]["holder_count"] == 9871507, "holder count parsed")
    check(abs((pack["info"]["dist_top_10"] or 0) - 38.0183) < 0.01,
          "top-10 concentration computed from holder list (38.02%)")
    check(abs((pack["top_holders"][0]["percentage"] or 0) - 20.5666) < 0.01,
          "largest holder row parsed (20.57%)")
    check(pack["top_holders"][0]["address"] ==
          "7VHUFJHWu2CuExkJcJrzhQPJ2oygupTWkL2A2For4BmE",
          "largest holder walletAddress parsed from live row shape")
    check(abs((pack["token"]["total_reserve_in_usd"] or 0) - 301700000.0) < 1,
          "total liquidity summed from pools ($301.7M)")
    check("mint_authority" in codes and codes["mint_authority"].severity == "low",
          "stablecoin mint authority scored at LOW severity (issuer design)")
    check("cmc_listed" in pos, "CoinMarketCap listing positive fires")
    check("many_holders" in pos and "deep_liquidity" in pos,
          "holder-base and liquidity positives fire")
    check(pack["coin"] and pack["coin"]["market_cap_rank"] == 6,
          "CMC rank merged from quotes endpoint")
    # Exact expected composition on the live-captured holder/security
    # fixtures: concentration high (20, top-10 = 38.02%) + single-whale
    # high (20, rank-1 wallet at 20.57%) + stablecoin-context mint
    # authority low (5) = 45. The live Solana scan runs no blacklist
    # check, so no blacklist flag fires.
    check(score.risk_score == 45 and score.grade == "HIGH",
          f"score composes as designed ({score.grade} {score.risk_score}/100)")
    check({"holder_concentration", "whale_holder", "mint_authority"} <= set(codes),
          "concentration / whale / mint-authority flags fire")
    check("blacklist_power" not in codes,
          "no blacklist flag: the live Solana scan has no blacklist item")
    check(pack["security"] and pack["security"]["risk_level"] == "safe"
          and pack["security"]["can_mint"] is True
          and pack["security"]["freeze_authority_scan"] is False,
          "security checklist parsed from live scan shape (level/mint/freeze)")
    check("Data by CoinMarketCap API" in memo, "memo carries CMC attribution")
    check("CoinMarketCap rank" in memo, "memo shows CMC rank row")
    check("CMC security risk score" not in memo,
          "memo does not fabricate a numeric scan score (vendor reports a level)")
    check("GeckoTerminal" not in memo and "CoinGecko API" not in memo,
          "memo has no CoinGecko leftovers")
    (samples / "usdc.md").write_text(memo)
    (samples / "usdc.json").write_text(json.dumps(
        {"pack": pack, "score": {"risk_score": score.risk_score, "grade": score.grade,
                                 "flags": [vars(f) for f in score.flags],
                                 "positives": [vars(p) for p in score.positives],
                                 "derived": score.derived}},
        indent=2, default=str))

    print("Case 2: minutes-old unlisted Pump.fun-style token (fixture)")
    pack, score, memo = run_case("newtoken", "Bp8k7kD13a3wAWCQ5jbTRakgGsAXWiEijFAVo7mzpump")
    codes = {f.code for f in score.flags}
    check(pack["security"] is None,
          "empty security record (data: []) degrades to 'no record'")
    check(pack["coin"] is None, "unlisted token has no CMC coin entry")
    check(pack["info"]["dist_top_10"] == 100.0,
          "top-10 concentration = 100% from 3-holder list")
    check({"holder_concentration", "few_holders", "thin_liquidity"} <= codes,
          "core red flags fire (concentration / few holders / thin liquidity)")
    check(score.grade == "EXTREME", f"grade EXTREME ({score.risk_score}/100)")
    check("security scan returned no record" in memo,
          "memo honestly discloses the missing security record")
    check("Not available from this API" in memo,
          "memo discloses CMC-unavailable signals (pool age / buy-sell)")
    check("Data by CoinMarketCap API" in memo, "memo carries CMC attribution")
    (samples / "runner-new-token.md").write_text(memo)
    (samples / "runner-new-token.json").write_text(json.dumps(
        {"pack": pack, "score": {"risk_score": score.risk_score, "grade": score.grade,
                                 "flags": [vars(f) for f in score.flags],
                                 "positives": [vars(p) for p in score.positives],
                                 "derived": score.derived}},
        indent=2, default=str))

    print()
    if FAILURES:
        print(f"{len(FAILURES)} assertion(s) FAILED")
        return 1
    print("All fixture assertions passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
