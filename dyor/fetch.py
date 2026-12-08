"""Assemble the data pack for one Solana mint address — CMC edition.

Every field in the returned pack comes straight from a CoinMarketCap API
response. Missing data stays None — the scoring layer only fires on
signals the pack actually supports, and the memo prints "n/a" rather
than inventing a number. Signals the CMC API does not expose at all
(pool creation timestamps, per-pool buy/sell counts) are recorded in
pack["unavailable"] so the memo can disclose the gap instead of staying
silent about it.

Field-shape note: the holders and security shapes below were VERIFIED
against live responses on 5 Dec 2026 (gate test): holder rows carry
walletAddress / balance / percent / publicName; the holder count is
{platformId, count (string), tokenAddress}; the security record is a
one-element list of checklist items (see the security block in
fetch_token_pack). The parsers still tolerate alternate spellings and
derive percentages from amounts + total supply when the API does not
state them, and holder rows degrade to empty on an unexpected payload
— the report never crashes on an unexpected holder payload. The token
/ pools parsers follow the fields published in CoinMarketCap's
official API reference (Dec 2026).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from .client import CMCClient, CMCError

NETWORK = "solana"


def _f(value: Any) -> Optional[float]:
    """Best-effort float conversion; APIs often ship numbers as strings."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _b(value: Any) -> Optional[bool]:
    """Normalize boolean-ish fields; anything unrecognized stays None
    (= not reported), never a guessed False."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "yes", "1"):
            return True
        if v in ("false", "no", "0"):
            return False
    return None


def _first(d: dict, *keys: str) -> Any:
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d.get(k)
    return None


def _data(payload: Optional[dict]) -> Any:
    if not payload:
        return None
    return payload.get("data")


def _listed_asset(payload: Optional[dict]) -> Optional[dict]:
    """Core /v2/info and /v3/quotes responses key `data` by CMC asset id
    (a dict of one entry when looked up by address). Return that entry,
    or None when the token is not CMC-listed."""
    data = _data(payload)
    # v3 quotes returns data as a LIST of assets (verified live
    # 8 Dec 2026); v2 info keys it by CMC asset id.
    if isinstance(data, list):
        for value in data:
            if isinstance(value, dict):
                return value
        return None
    if isinstance(data, dict) and data:
        # A direct object (no id keys) is also possible in some shapes.
        if "id" in data or "symbol" in data:
            return data
        for value in data.values():
            if isinstance(value, dict):
                return value
    return None


def _holder_rows(payload: Optional[dict]) -> list[dict]:
    """Extract holder rows from a /v1/dex/holders/list response,
    tolerating the plausible container and key spellings."""
    data = _data(payload)
    items: Any = None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("holders", "list", "items", "records", "data"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
    rows: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                # Live shape (verified 5 Dec 2026): rows carry
                # walletAddress / balance / percent / publicName.
                "address": _first(item, "walletAddress", "wallet_address",
                                  "address", "holder_address", "wallet"),
                "amount": _f(_first(item, "amount", "balance", "quantity",
                                    "token_amount")),
                "percentage": _f(_first(item, "percentage", "percent",
                                        "share", "ratio", "holding_percent")),
                "is_contract": _b(_first(item, "is_contract")),
                "label": _first(item, "publicName", "label", "tag", "name"),
            }
        )
    return rows


def _top_n_share(rows: list[dict], n: int) -> Optional[float]:
    pcts = sorted(
        (r["percentage"] for r in rows if r.get("percentage") is not None),
        reverse=True,
    )
    if not pcts:
        return None
    return sum(pcts[:n])


def fetch_token_pack(client: CMCClient, mint: str) -> dict:
    """Fetch everything DYOR knows how to use about one mint, from CMC.

    Returns a plain dict (the "data pack") consumed by scoring + memo.
    Raises CMCError if the token itself cannot be found at all.
    """
    pack: dict[str, Any] = {
        "mint": mint,
        "network": NETWORK,
        "data_source": "CoinMarketCap API",
        "api_mode": "keyed" if client.keyed else "keyless",
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "errors": [],
        "unavailable": [],
    }

    # 1) DEX token data (price, FDV, market cap, volume, % changes).
    # Degrade honestly if this endpoint is down (it returned HTTP 500
    # "The system is busy" for days in Dec 2026 while holders/security
    # stayed live): token fields stay None, the error is disclosed in
    # the memo, and section 6 backfills what the core info/quotes
    # endpoints can prove for CMC-listed tokens.
    try:
        token_payload = client.dex_token(NETWORK, mint)
        t = _data(token_payload)
    except CMCError as exc:
        t = None
        pack["errors"].append(f"dex/token unavailable: {exc}")
        pack["unavailable"].append(
            "The CoinMarketCap DEX token endpoint (/v1/dex/token) did "
            "not answer for this report, so DEX price/liquidity fields "
            "may be missing or backfilled from core CMC listing data."
        )
    if not isinstance(t, dict):
        t = {}
    pack["token"] = {
        "name": t.get("name"),
        "symbol": t.get("symbol"),
        "decimals": None,  # not exposed by the CMC DEX token response
        "image_url": t.get("logo"),
        "cmc_dex_id": t.get("id"),
        "price_usd": _f(t.get("price")),
        "fdv_usd": _f(t.get("fully_diluted_market_cap")),
        "market_cap_usd": _f(t.get("market_cap")),
        "total_supply": _f(t.get("total_supply")),
        "circulating_supply": _f(t.get("circulating_supply")),
        "volume_usd_h24": _f(t.get("volume_24h")),
        "volume_usd_h6": None,  # not exposed by CMC DEX token
        "volume_usd_h1": None,  # not exposed by CMC DEX token
        "price_change_h24": _f(t.get("percent_change_24h")),
        "price_change_h6": None,
        "price_change_h1": _f(t.get("percent_change_1h")),
        "total_reserve_in_usd": _f(t.get("liquidity")),  # often absent; pools fill it
        "date_added": t.get("date_added"),
    }

    # 2) Pools: per-pool liquidity / volume; total liquidity is summed
    # from the pools (the DEX token response does not reliably carry it).
    pools: list[dict] = []
    try:
        pools_payload = client.dex_token_pools(NETWORK, mint)
        pdata = _data(pools_payload)
        items = []
        if isinstance(pdata, dict):
            items = pdata.get("pools") or pdata.get("data") or []
        elif isinstance(pdata, list):
            items = pdata
        for item in items:
            if not isinstance(item, dict):
                continue
            base = (item.get("base_token") or {}).get("symbol")
            quote = (item.get("quote_token") or {}).get("symbol")
            name = f"{base}/{quote}" if base and quote else None
            pools.append(
                {
                    "name": name,
                    "address": item.get("pool_address"),
                    "dex": item.get("dex_name"),
                    # CMC does not document a pool creation timestamp;
                    # accept one if a live response happens to carry it.
                    "created_at": _first(item, "pool_created_at", "created_at",
                                         "pubAt", "date_added"),
                    "reserve_in_usd": _f(item.get("liquidity")),
                    "volume_usd_h24": _f(item.get("volume_24h")),
                    "price_change_h24": _f(item.get("percent_change_24h")),
                    # Per-pool buy/sell counts are not exposed by the CMC
                    # DEX API (only a raw swap list) — left unavailable.
                    "buys_h24": None,
                    "sells_h24": None,
                    "buyers_h24": None,
                    "sellers_h24": None,
                }
            )
    except CMCError as exc:
        pack["errors"].append(f"pools unavailable: {exc}")
    pack["pools"] = pools
    pack["pool_count"] = len(pools)
    pack["top_pool"] = max(pools, key=lambda p: p["reserve_in_usd"] or 0,
                           default=None)

    # Market-age proxy: earliest pool creation if CMC ever reports it,
    # otherwise the date CMC first tracked the token (a coarser proxy —
    # a token can trade before CMC picks it up, never after; the memo
    # labels which one was used via pack["age_source"]).
    created = sorted(p["created_at"] for p in pools if p.get("created_at"))
    if created:
        pack["earliest_pool_created_at"] = created[0]
        pack["age_source"] = "pool_created_at"
    elif pack["token"].get("date_added"):
        pack["earliest_pool_created_at"] = pack["token"]["date_added"]
        pack["age_source"] = "cmc_date_added"
    else:
        pack["earliest_pool_created_at"] = None
        pack["age_source"] = None
    if not created:
        pack["unavailable"].append(
            "Pool creation timestamps are not exposed by the CoinMarketCap "
            "DEX API, so market age is proxied by the date CoinMarketCap "
            "first tracked the token."
        )
    pack["unavailable"].append(
        "Per-pool 24h buy/sell counts are not exposed by the CoinMarketCap "
        "DEX API, so the sell-pressure check does not run in this edition."
    )

    # Brand-new tokens: aggregate liquidity/volume from pools when the
    # token-level fields are missing (still 100% fetched data), and
    # record the provenance so the memo can disclose it.
    aggregated: list[str] = []
    if pack["token"]["total_reserve_in_usd"] is None:
        reserves = [p["reserve_in_usd"] for p in pools if p["reserve_in_usd"] is not None]
        if reserves:
            pack["token"]["total_reserve_in_usd"] = sum(reserves)
            aggregated.append("total DEX liquidity")
    if pack["token"]["volume_usd_h24"] is None:
        volumes = [p["volume_usd_h24"] for p in pools if p["volume_usd_h24"] is not None]
        if volumes:
            pack["token"]["volume_usd_h24"] = sum(volumes)
            aggregated.append("24h volume")
    pack["pool_aggregated_fields"] = aggregated

    # 3) Holders: count + top-holder list (concentration computed here).
    holder_count: Optional[int] = None
    try:
        count_data = _data(client.dex_holders_count(NETWORK, mint))
        raw_count = None
        if isinstance(count_data, dict):
            raw_count = _first(count_data, "count", "holder_count",
                               "holders_count", "total_holders", "total")
        elif isinstance(count_data, (int, float)):
            raw_count = count_data
        if raw_count is not None:
            holder_count = int(float(raw_count))
    except CMCError as exc:
        pack["errors"].append(f"holder count unavailable: {exc}")

    top_holders: Optional[list[dict]] = None
    try:
        rows = _holder_rows(client.dex_holders_list(NETWORK, mint))
        # Derive percentages from amounts when the API omits them.
        total_supply = pack["token"].get("total_supply")
        for r in rows:
            if r["percentage"] is None and r["amount"] is not None and total_supply:
                r["percentage"] = r["amount"] / total_supply * 100.0
        rows = [r for r in rows if r["address"] or r["percentage"] is not None]
        rows.sort(key=lambda r: r["percentage"] or 0, reverse=True)
        top_holders = rows or None
    except CMCError as exc:
        pack["errors"].append(f"top holders list unavailable: {exc}")
    pack["top_holders"] = top_holders

    # 4) Security scan (third-party vendors surfaced by CMC — sources
    # seen live: BINANCE, W3W). Live shape (verified 5 Dec 2026):
    # `data` is a LIST holding one record: {securityLevel, extra,
    # securityItems[], solanaDisplay, ...}. Each securityItem is one
    # checklist risk: {riskCode (sometimes null), code, riskyLevel,
    # isHit} — isHit says whether the risk was detected. The vendor
    # reports a level ("safe"/"caution"/...), NOT a numeric score, so
    # overall_risk_score stays None rather than being invented; the
    # item-level powers below are what scoring consumes. The `extra`
    # block varies by source (BINANCE carries buyTax/sellTax; W3W
    # carries isVerified/isFlaggedByVendor instead) — absent fields
    # stay None.
    security: Optional[dict] = None
    try:
        s = _data(client.dex_security_detail(NETWORK, mint))
        record: Optional[dict] = None
        if isinstance(s, list) and s and isinstance(s[0], dict):
            record = s[0]
        elif isinstance(s, dict) and s:
            record = s
        if record:
            items = [it for it in (record.get("securityItems") or [])
                     if isinstance(it, dict)]

            def _item_hit(risk_codes: tuple = (),
                          code_contains: Optional[str] = None) -> Optional[bool]:
                """isHit of the matching checklist item; None when the
                scan did not run that check at all."""
                for it in items:
                    if it.get("riskCode") in risk_codes:
                        return _b(it.get("isHit"))
                    if code_contains and code_contains.lower() in \
                            (it.get("code") or "").lower():
                        return _b(it.get("isHit"))
                return None

            def _yn(value: Any) -> Optional[bool]:
                if isinstance(value, str):
                    v = value.strip().lower()
                    if v == "yes":
                        return True
                    if v == "no":
                        return False
                return None

            extra = record.get("extra") or {}
            display = record.get("solanaDisplay") or {}
            buy_tax = _f(extra.get("buyTax"))
            sell_tax = _f(extra.get("sellTax"))
            taxes = [t for t in (buy_tax, sell_tax) if t is not None]
            can_mint = _item_hit(("mintable",))
            if can_mint is None:
                can_mint = _yn(display.get("mintableStatus"))
            freeze = _item_hit(code_contains="Freezable")
            if freeze is None:
                freeze = _yn(display.get("freezableStatus"))
            security = {
                "overall_risk_score": None,  # vendor reports a level only
                "risk_level": record.get("securityLevel"),
                "contract_verified": None,
                "audited": None,
                "can_mint": can_mint,
                "can_pause": _item_hit(("transfer_pausable", "pausable"),
                                       code_contains="Paused"),
                "can_blacklist": _item_hit(("blacklist_function", "blacklist")),
                "can_modify_fees": _item_hit(("tax_modifiable",)),
                "is_renounced": None,
                "is_honeypot": _item_hit(("honeypot",)),
                # No vendor high-tax flag in this shape; derive the
                # boolean deterministically from the reported taxes.
                "has_high_tax": (max(taxes) >= 10.0) if taxes else None,
                "buy_tax_percent": buy_tax,
                "sell_tax_percent": sell_tax,
                "liquidity_locked": None,
                "liquidity_locked_percent": None,
                "sec_top_10_percent": None,
                "sec_top_100_percent": None,
                "sec_holder_count": None,
                "warnings": [it.get("des") for it in items
                             if it.get("isHit") and it.get("des")],
                "scan_source": extra.get("source"),
                "freeze_authority_scan": freeze,
            }
            # A record with neither a level nor any checklist item is
            # no record at all — treat it as absent so the memo
            # discloses the gap instead of implying a clean scan.
            if not items and not record.get("securityLevel"):
                security = None
    except CMCError as exc:
        pack["errors"].append(f"security detail unavailable: {exc}")
    pack["security"] = security

    # 5) Info block consumed by scoring + memo. Authority mapping: the
    # security scan explicitly checks mintable and freezable-authority
    # status for Solana mints (checklist items + solanaDisplay), so
    # both map directly; a check the vendor did not run (or rates
    # "Unknown") stays None rather than being guessed from other
    # powers — pause/blacklist are scored as their own signals.
    dist10 = _top_n_share(top_holders or [], 10)
    dist25 = _top_n_share(top_holders or [], 25)
    dist50 = _top_n_share(top_holders or [], 50)
    dist100 = _top_n_share(top_holders or [], 100)
    if dist10 is None and security:
        dist10 = security.get("sec_top_10_percent")
    if dist100 is None and security:
        dist100 = security.get("sec_top_100_percent")
    if holder_count is None and security and security.get("sec_holder_count"):
        try:
            holder_count = int(security["sec_holder_count"])
        except (TypeError, ValueError):
            pass
    pack["info"] = {
        "description": None,  # filled below when the token is CMC-listed
        "websites": [],
        "twitter_handle": None,
        "telegram_handle": None,
        "discord_url": None,
        "holder_count": holder_count,
        "dist_top_10": dist10,
        "dist_top_25": dist25,
        "dist_top_50": dist50,
        "dist_top_100": dist100,
        "mint_authority": security.get("can_mint") if security else None,
        "freeze_authority": security.get("freeze_authority_scan") if security else None,
        "is_honeypot": security.get("is_honeypot") if security else None,
    }

    # 6) Core CMC listing data, when the token is listed there:
    # rank + tags (stablecoin context) + description/socials.
    pack["coin"] = None
    try:
        info_asset = _listed_asset(client.crypto_info_by_address(mint))
    except CMCError as exc:
        info_asset = None
        pack["errors"].append(f"coin info unavailable: {exc}")
    if info_asset:
        urls = info_asset.get("urls") or {}
        websites = urls.get("website") or []
        twitter = urls.get("twitter") or []
        telegram = urls.get("telegram") or []
        pack["info"]["description"] = info_asset.get("description")
        pack["info"]["websites"] = websites
        if twitter:
            handle = twitter[0].rstrip("/").split("/")[-1]
            pack["info"]["twitter_handle"] = handle or None
        if telegram:
            pack["info"]["telegram_handle"] = telegram[0].rstrip("/").split("/")[-1] or None
        pack["coin"] = {
            "id": info_asset.get("id"),
            "slug": info_asset.get("slug"),
            "market_cap_rank": None,  # filled from quotes below
            "categories": info_asset.get("tags") or [],
            "genesis_date": None,
            "ath_usd": None,
            "ath_change_percentage": None,
            "atl_usd": None,
        }
        try:
            # v3 quotes rejects bare address lookups (verified live
            # 8 Dec 2026); resolve by the CMC id from info instead.
            if info_asset.get("id") is not None:
                quote_asset = _listed_asset(
                    client.crypto_quotes_by_id(info_asset["id"]))
            else:
                quote_asset = _listed_asset(
                    client.crypto_quotes_by_address(mint))
        except CMCError as exc:
            quote_asset = None
            pack["errors"].append(f"coin quotes unavailable: {exc}")
        if quote_asset:
            pack["coin"]["market_cap_rank"] = quote_asset.get("cmc_rank")
            if pack["coin"]["id"] is None:
                pack["coin"]["id"] = quote_asset.get("id")
            if pack["coin"]["slug"] is None:
                pack["coin"]["slug"] = quote_asset.get("slug")
            # Backfill token fields the DEX endpoint could not supply,
            # from the core CMC quote (still fetched CMC data; the
            # dex/token gap stays disclosed in pack["unavailable"]).
            # v3 quotes: quote is a list of per-currency entries
            # (verified live 8 Dec 2026); older shapes key it by code.
            raw_quote = quote_asset.get("quote") or {}
            if isinstance(raw_quote, list):
                usd = next((q for q in raw_quote if isinstance(q, dict)
                            and q.get("symbol") in (None, "USD")), {})
            else:
                usd = raw_quote.get("USD") or {}
            backfill = {
                "name": quote_asset.get("name") or info_asset.get("name"),
                "symbol": quote_asset.get("symbol") or info_asset.get("symbol"),
                "image_url": info_asset.get("logo"),
                "price_usd": _f(usd.get("price")),
                "fdv_usd": _f(usd.get("fully_diluted_market_cap")),
                "market_cap_usd": _f(usd.get("market_cap")),
                "total_supply": _f(quote_asset.get("total_supply")),
                "circulating_supply": _f(quote_asset.get("circulating_supply")),
                "volume_usd_h24": _f(usd.get("volume_24h")),
                "price_change_h24": _f(usd.get("percent_change_24h")),
                "price_change_h1": _f(usd.get("percent_change_1h")),
                "date_added": quote_asset.get("date_added"),
            }
            for key, value in backfill.items():
                if pack["token"].get(key) is None and value is not None:
                    pack["token"][key] = value

    # Nothing at all came back: the mint is unknown to every CMC
    # surface we can reach — that is a genuine not-found.
    if (not pack["token"].get("symbol") and not pack["coin"]
            and pack["info"]["holder_count"] is None
            and not pack["security"]):
        raise CMCError(f"token {mint} not found on {NETWORK}", status=404)

    pack["credits_used"] = client.credits_used
    return pack
