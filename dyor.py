#!/usr/bin/env python3
"""DYOR CLI — Solana token due-diligence agent (CoinMarketCap edition).

Usage:
    python3 dyor.py <solana-mint-address> [--save FILE] [--json FILE]

Prints a due-diligence memo whose every number is templated from data
fetched live from the CoinMarketCap API. Set CMC_API_KEY to use your own
key (the hackathon campaign key); without one, CoinMarketCap's keyless
Public API is used and rate limits are much tighter.

Front-ends: this module is the CLI front-end. The pipeline functions
(fetch_token_pack -> score_token -> MemoWriter.write) are front-end
agnostic so a Telegram bot can call them directly.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

from dyor.client import CMCClient, CMCError
from dyor.fetch import fetch_token_pack
from dyor.memo import TemplateMemoWriter
from dyor.scoring import score_token

BASE58_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def build_report(mint: str, client: CMCClient | None = None) -> str:
    """Full pipeline for one mint. Reusable by any front-end."""
    client = client or CMCClient()
    pack = fetch_token_pack(client, mint)
    score = score_token(pack)
    return TemplateMemoWriter().write(pack, score)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DYOR — Solana token due diligence")
    parser.add_argument("mint", help="Solana token mint address")
    parser.add_argument("--save", metavar="FILE", help="also write the memo to FILE")
    parser.add_argument("--json", metavar="FILE",
                        help="also write the raw data pack + score to FILE as JSON")
    args = parser.parse_args(argv)

    if not BASE58_RE.match(args.mint):
        print(f"error: '{args.mint}' does not look like a Solana mint address",
              file=sys.stderr)
        return 2

    client = CMCClient()
    try:
        pack = fetch_token_pack(client, args.mint)
    except CMCError as exc:
        print(f"error: could not fetch data for {args.mint}: {exc}", file=sys.stderr)
        return 1

    score = score_token(pack)
    memo = TemplateMemoWriter().write(pack, score)
    print(memo)

    if args.save:
        with open(args.save, "w", encoding="utf-8") as fh:
            fh.write(memo)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "pack": pack,
                    "score": {
                        "risk_score": score.risk_score,
                        "grade": score.grade,
                        "flags": [vars(f) for f in score.flags],
                        "positives": [vars(p) for p in score.positives],
                        "derived": score.derived,
                    },
                },
                fh,
                indent=2,
                default=str,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
