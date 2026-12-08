"""DYOR — Solana Token Due-Diligence Agent (CoinMarketCap edition).

Pipeline: Solana mint address -> CoinMarketCap data pack -> deterministic
red-flag scoring -> templated memo (every number comes from fetched data).

This package is the CoinMarketCap port of DYOR, built new for the
"Build with CMC API" Hackathon Round 2 (Dec 2026). The scoring and memo
layers carry over from the original CoinGecko edition; the data layer
(dyor/client.py + dyor/fetch.py) is a new CoinMarketCap integration.
"""

__version__ = "0.2.0-cmc"
