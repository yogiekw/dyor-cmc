"""CoinMarketCap API client for DYOR (CMC port).

This client is the NEW CoinMarketCap integration built for the
"Build with CMC API" Hackathon Round 2 (DoraHacks, AI Agents and
Automation track, Dec 2026). It replaces the CoinGecko client of the
original DYOR; the scoring/memo layers above it are unchanged in design.

Key handling (mirrors the original client's pattern):
- If CMC_API_KEY is set, requests go to https://pro-api.coinmarketcap.com
  with the key in the X-CMC_PRO_API_KEY header.
- If no env key is set, the client tries the Muse vault connectors
  custom.coinmarketcap and then custom.cmc, using the credential
  surrogate the same way the original client used the CoinGecko
  connectors. The real key is swapped in by the credential layer on
  requests to the registered CoinMarketCap host.
- With no key at all, the client falls back to CoinMarketCap's keyless
  Public API (https://pro-api.coinmarketcap.com/public-api/...), which
  serves a documented subset of the same endpoints — including the DEX
  token / pools / holders / security endpoints used here — with tight
  anonymous rate limits. Keyless mode is a development fallback; the
  hackathon rules require using your own campaign key for the entry.

Every response uses the CMC envelope {"status": {...}, "data": ...};
a non-zero status.error_code raises CMCError even when HTTP is 200.

All requests are spaced out and retried with backoff on HTTP 429.
DEX endpoints bill one flat credit per call; status.credit_count is
accumulated on the client for reporting.
"""

from __future__ import annotations

import os
import time
from typing import Any, Optional

import requests

CMC_BASE = "https://pro-api.coinmarketcap.com"
CMC_KEYLESS_BASE = "https://pro-api.coinmarketcap.com/public-api"

USER_AGENT = "dyor-cmc/0.1 (Build with CMC API hackathon build)"


class CMCError(Exception):
    """Raised when an endpoint fails after retries or returns an
    API-level error in the status envelope."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def _vault_key(connector: str) -> Optional[str]:
    """Return a credential surrogate from a Muse vault connector.

    The surrogate is not the real key; the credential layer swaps it for
    the stored key on requests to the registered host. Any failure
    (connector missing, authd down) returns None.
    """
    try:
        import sys

        sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
        from dynamic_credentials import dynamic_credential_entry

        entry = dynamic_credential_entry(connector, "access_token")
        surrogate = str(entry.get("surrogate", "")).strip()
        return surrogate or None
    except Exception:
        return None


class CMCClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        min_interval: Optional[float] = None,
        max_retries: int = 4,
        session: Optional[requests.Session] = None,
    ):
        self.api_key = api_key if api_key is not None else os.environ.get("CMC_API_KEY")
        if not self.api_key:
            self.api_key = _vault_key("custom.coinmarketcap")
        if not self.api_key:
            self.api_key = _vault_key("custom.cmc")
        self.keyed = bool(self.api_key)
        self.base = CMC_BASE if self.keyed else CMC_KEYLESS_BASE
        # Keyless anonymous limits are tight and shared per IP; be polite.
        if min_interval is None:
            min_interval = 0.3 if self.keyed else 3.0
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        if self.api_key:
            self.session.headers.update({"X-CMC_PRO_API_KEY": self.api_key})
        self._last_call = 0.0
        self.credits_used = 0

    # -- low level ---------------------------------------------------------

    def _request(self, method: str, path: str, params: Optional[dict] = None,
                 body: Optional[dict] = None) -> Any:
        url = f"{self.base}{path}"
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                resp = self.session.request(
                    method, url, params=params, json=body, timeout=30
                )
            except requests.RequestException as exc:  # network hiccup
                last_exc = exc
                time.sleep(min(2 ** attempt * 2, 30))
                continue
            finally:
                self._last_call = time.time()
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if retry_after else min(2 ** attempt * 5, 60)
                last_exc = CMCError(f"rate limited on {path}", status=429)
                time.sleep(delay)
                continue
            try:
                payload = resp.json()
            except ValueError:
                raise CMCError(
                    f"{method} {path} failed: HTTP {resp.status_code}: "
                    f"non-JSON response: {resp.text[:200]}",
                    status=resp.status_code,
                )
            status = payload.get("status") or {}
            error_code = status.get("error_code")
            self.credits_used += int(status.get("credit_count") or 0)
            if resp.status_code >= 400 or (error_code not in (0, "0", None)):
                raise CMCError(
                    f"{method} {path} failed: HTTP {resp.status_code}, "
                    f"error_code={error_code}: {status.get('error_message')}",
                    status=resp.status_code,
                )
            return payload
        raise CMCError(
            f"{method} {path} failed after {self.max_retries + 1} attempts: {last_exc}",
            status=getattr(last_exc, "status", None),
        )

    def _get(self, path: str, params: Optional[dict] = None) -> Any:
        return self._request("GET", path, params=params)

    def _post(self, path: str, body: dict) -> Any:
        return self._request("POST", path, body=body)

    # -- DEX: token / pools --------------------------------------------------

    def dex_token(self, network_slug: str, address: str) -> dict:
        """Token details: price, market cap, FDV, volume, % changes,
        supply, date_added (when CMC first tracked the token)."""
        return self._get(
            "/v1/dex/token",
            params={"network_slug": network_slug, "contract_address": address},
        )

    def dex_token_pools(self, network_slug: str, address: str,
                        limit: int = 100) -> dict:
        """Pools holding the token, sorted by liquidity descending."""
        return self._get(
            "/v1/dex/token/pools",
            params={
                "network_slug": network_slug,
                "contract_address": address,
                "sort": "liquidity",
                "sort_dir": "desc",
                "limit": limit,
            },
        )

    # -- DEX: holders ---------------------------------------------------------
    # NOTE: the holder endpoints take `platform` + `tokenAddress`
    # (camelCase), unlike the token/pools endpoints which take
    # `network_slug` + `contract_address`. Verified against the official
    # API reference (coinmarketcap.com/api/documentation, Dec 2026).

    def dex_holders_count(self, platform: str, address: str) -> dict:
        """Total holder count for a token."""
        return self._get(
            "/v1/dex/holders/count",
            params={"platform": platform, "tokenAddress": address},
        )

    def dex_holders_list(self, platform: str, address: str,
                         tag: str = "tag_all") -> dict:
        """Top holder list (POST). Used to compute top-N concentration
        shares client-side and to name the largest wallets."""
        return self._post(
            "/v1/dex/holders/list",
            body={"tokenAddress": address, "platform": platform, "tag": tag},
        )

    # -- DEX: security ---------------------------------------------------------

    def dex_security_detail(self, platform_name: str, address: str) -> dict:
        """Third-party security scan (vendor sources include Binance /
        W3W): a checklist of risk items (mintable, freezable, honeypot,
        blacklist, taxes, ...) plus an overall securityLevel.

        NOTE: unlike the token/pools endpoints, this one takes
        `platformName` + `address` — the `network_slug` +
        `contract_address` spelling is rejected with HTTP 400
        (verified live 5 Dec 2026, against CMC's own academy guides).
        Solana mints DO return real records; individual items and the
        `extra` block vary by vendor source, so callers must degrade
        gracefully."""
        return self._get(
            "/v1/dex/security/detail",
            params={"platformName": platform_name, "address": address},
        )

    # -- Core market data (listed assets only) --------------------------------

    def crypto_info_by_address(self, address: str) -> dict:
        """Metadata for a CMC-listed asset by contract address:
        description, urls (website/socials), tags (drives the
        stablecoin context rule). Unlisted tokens return no match."""
        return self._get("/v2/cryptocurrency/info", params={"address": address})

    def crypto_quotes_by_address(self, address: str) -> dict:
        """Latest quote for a CMC-listed asset by contract address:
        cmc_rank + USD quote. Unlisted tokens return no match.

        NOTE: verified live 8 Dec 2026 — the v3 quotes endpoint rejects
        a bare `address` lookup (HTTP 400, "'value' must contain at
        least one of [id, symbol, slug]"), so callers should resolve
        the CMC id via crypto_info_by_address first and use
        crypto_quotes_by_id."""
        return self._get(
            "/v3/cryptocurrency/quotes/latest",
            params={"address": address, "convert": "USD"},
        )

    def crypto_quotes_by_id(self, cmc_id: int) -> dict:
        """Latest quote for a CMC-listed asset by CMC id."""
        return self._get(
            "/v3/cryptocurrency/quotes/latest",
            params={"id": cmc_id, "convert": "USD"},
        )
