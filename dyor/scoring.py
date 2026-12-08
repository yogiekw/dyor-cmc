"""Deterministic red-flag scoring for DYOR.

Every rule reads only numbers that are present in the data pack; a rule
whose inputs are missing simply does not fire. Each fired rule produces a
flag with a severity and the exact figures behind it, so the memo can show
its working. Points are summed into a 0-100 risk score (higher = riskier)
and mapped to a grade.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

SEVERITY_POINTS = {"critical": 30, "high": 20, "medium": 10, "low": 5}


@dataclass
class Flag:
    code: str
    severity: str  # critical | high | medium | low
    title: str
    detail: str  # templated from fetched numbers only
    points: int = field(init=False)

    def __post_init__(self):
        self.points = SEVERITY_POINTS[self.severity]


@dataclass
class Positive:
    code: str
    title: str
    detail: str


@dataclass
class ScoreResult:
    risk_score: int
    grade: str  # LOW | MODERATE | HIGH | EXTREME
    flags: list[Flag]
    positives: list[Positive]
    derived: dict  # ratios etc. computed from the pack, reused by the memo


def _grade(score: int) -> str:
    if score >= 60:
        return "EXTREME"
    if score >= 40:
        return "HIGH"
    if score >= 20:
        return "MODERATE"
    return "LOW"


def _age_days(pack: dict) -> Optional[float]:
    raw = pack.get("earliest_pool_created_at")
    if not raw:
        return None
    try:
        created = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    delta = datetime.now(timezone.utc) - created
    return max(delta.total_seconds() / 86400.0, 0.0)


def score_token(pack: dict) -> ScoreResult:
    t = pack["token"]
    info = pack["info"]
    flags: list[Flag] = []
    positives: list[Positive] = []
    derived: dict = {}

    fdv = t.get("fdv_usd")
    liq = t.get("total_reserve_in_usd")
    vol24 = t.get("volume_usd_h24")
    change24 = t.get("price_change_h24")

    # --- derived ratios ---------------------------------------------------
    if liq is not None and fdv:
        derived["liquidity_fdv_pct"] = liq / fdv * 100.0
    if vol24 is not None and fdv:
        derived["volume_fdv_ratio"] = vol24 / fdv
    age = _age_days(pack)
    derived["age_days"] = age
    top_pool = pack.get("top_pool")
    if top_pool and liq:
        derived["top_pool_liquidity_share_pct"] = (
            (top_pool.get("reserve_in_usd") or 0) / liq * 100.0
        )

    # --- holder concentration --------------------------------------------
    top10 = info.get("dist_top_10")
    if top10 is not None:
        conc_note = ""
        if (info.get("holder_count") or 0) >= 100_000:
            conc_note = (" For established tokens this figure typically "
                         "includes exchange, treasury and vesting wallets, "
                         "which this API tier does not label.")
        if top10 >= 50:
            flags.append(Flag("holder_concentration", "critical",
                              "Extreme holder concentration",
                              f"Top 10 holders control {top10:.1f}% of supply.{conc_note}"))
        elif top10 >= 30:
            flags.append(Flag("holder_concentration", "high",
                              "High holder concentration",
                              f"Top 10 holders control {top10:.1f}% of supply.{conc_note}"))
        elif top10 >= 15:
            flags.append(Flag("holder_concentration", "medium",
                              "Notable holder concentration",
                              f"Top 10 holders control {top10:.1f}% of supply.{conc_note}"))
        else:
            positives.append(Positive("holder_distribution", "Distributed supply",
                                      f"Top 10 holders control only {top10:.1f}% of supply."))
    top1 = None
    if pack.get("top_holders"):
        top1 = pack["top_holders"][0].get("percentage")
    if top1 is not None and top1 >= 20:
        flags.append(Flag("whale_holder", "high", "Single dominant holder",
                          f"The largest single wallet holds {top1:.1f}% of supply."))

    holders = info.get("holder_count")
    if holders is not None:
        if holders < 100:
            flags.append(Flag("few_holders", "high", "Very few holders",
                              f"Only {holders} holder wallets reported."))
        elif holders < 500:
            flags.append(Flag("few_holders", "medium", "Small holder base",
                              f"Only {holders} holder wallets reported."))
        elif holders >= 10000:
            positives.append(Positive("many_holders", "Broad holder base",
                                      f"{holders:,} holder wallets reported."))

    # --- liquidity ---------------------------------------------------------
    if liq is not None:
        if liq < 10_000:
            flags.append(Flag("thin_liquidity", "high", "Very thin liquidity",
                              f"Total DEX liquidity is ${liq:,.0f} across all pools."))
        elif liq < 50_000:
            flags.append(Flag("thin_liquidity", "medium", "Thin liquidity",
                              f"Total DEX liquidity is ${liq:,.0f} across all pools."))
        elif liq >= 1_000_000:
            positives.append(Positive("deep_liquidity", "Deep liquidity",
                                      f"Total DEX liquidity is ${liq:,.0f}."))
    liq_ratio = derived.get("liquidity_fdv_pct")
    # The ratio only bites when absolute liquidity is also limited — a token
    # with eight figures of DEX liquidity is not exit-constrained whatever
    # the ratio says (e.g. USDC: $304M liquidity vs a multi-billion FDV).
    if liq_ratio is not None and liq is not None and liq < 10_000_000:
        if liq_ratio < 2:
            flags.append(Flag("low_liquidity_ratio", "high",
                              "Liquidity is tiny next to valuation",
                              f"Liquidity equals {liq_ratio:.2f}% of FDV."))
        elif liq_ratio < 5:
            flags.append(Flag("low_liquidity_ratio", "medium",
                              "Liquidity is small next to valuation",
                              f"Liquidity equals {liq_ratio:.2f}% of FDV."))

    # --- age ---------------------------------------------------------------
    # In the CMC edition the age input is the earliest pool creation when
    # CMC reports one, else the date CMC first tracked the token
    # (pack["age_source"] says which; the wording follows it).
    age_noun = ("Earliest tracked pool" if pack.get("age_source") == "pool_created_at"
                else "CoinMarketCap tracking start")
    if age is not None:
        if age < 1:
            flags.append(Flag("brand_new", "high", "Brand-new market",
                              f"{age_noun} is {age * 24:.0f} hours old."))
        elif age < 7:
            flags.append(Flag("very_young", "medium", "Very young market",
                              f"{age_noun} is {age:.1f} days old."))
        elif age < 30:
            flags.append(Flag("young", "low", "Young market",
                              f"{age_noun} is {age:.0f} days old."))
        elif age >= 365:
            positives.append(Positive("established", "Established market",
                                      f"{age_noun} is {age / 365.25:.1f} years old."))

    # --- volume patterns ---------------------------------------------------
    vol_ratio = derived.get("volume_fdv_ratio")
    if vol24 is not None:
        if vol24 < 100:
            flags.append(Flag("dead_volume", "high", "Almost no trading",
                              f"24h volume is ${vol24:,.0f}."))
        elif vol24 < 5_000:
            flags.append(Flag("low_volume", "medium", "Low trading volume",
                              f"24h volume is ${vol24:,.0f}."))
    if vol_ratio is not None and vol_ratio > 3:
        flags.append(Flag("extreme_churn", "medium", "Extreme volume churn",
                          f"24h volume is {vol_ratio:.1f}x the entire FDV — "
                          "a pattern consistent with wash trading or a frenzy."))
    if top_pool:
        buys, sells = top_pool.get("buys_h24"), top_pool.get("sells_h24")
        if buys and sells and sells > 2 * buys and sells >= 50:
            flags.append(Flag("sell_pressure", "medium", "Heavy sell pressure",
                              f"Top pool saw {sells} sells vs {buys} buys in 24h."))

    # --- price volatility --------------------------------------------------
    if change24 is not None:
        if abs(change24) > 100:
            flags.append(Flag("extreme_move", "high", "Extreme 24h price move",
                              f"Price moved {change24:+.1f}% in 24h."))
        elif abs(change24) > 50:
            flags.append(Flag("big_move", "medium", "Large 24h price move",
                              f"Price moved {change24:+.1f}% in 24h."))

    # --- authorities / honeypot (only when the API reports them) ----------
    # For fiat-backed stablecoins the issuer keeping mint/freeze authority
    # is the regulatory design, not a hidden rug switch — same facts, lower
    # severity, and the memo says why. Tags come from CoinMarketCap data.
    categories = ((pack.get("coin") or {}).get("categories")) or []
    is_stablecoin = any("stablecoin" in c.lower() for c in categories)
    auth_severity = "low" if is_stablecoin else "high"
    auth_note = (" This is the issuer's regulatory design for a fiat-backed "
                 "stablecoin." if is_stablecoin else "")
    if info.get("is_honeypot") is True:
        flags.append(Flag("honeypot", "critical", "Flagged as honeypot",
                          "CoinMarketCap's security scan flags this token "
                          "as a honeypot risk."))
    if info.get("mint_authority") is True:
        flags.append(Flag("mint_authority", auth_severity,
                          "Mint authority still active",
                          "New supply can still be minted by the authority "
                          "holder." + auth_note))
    if info.get("freeze_authority") is True:
        flags.append(Flag("freeze_authority", auth_severity,
                          "Freeze authority still active",
                          "The authority holder can freeze token accounts."
                          + auth_note))
    if info.get("mint_authority") is False and info.get("freeze_authority") is False:
        positives.append(Positive("authorities_revoked", "Authorities revoked",
                                  "Mint and freeze authorities are reported as revoked/none."))

    # --- CoinMarketCap security scan (replaces the GT score rules) ---------
    # The scan is a third-party product surfaced via /v1/dex/security/
    # detail; any field may be absent for Solana mints, in which case
    # none of these rules fire and the memo discloses the gap.
    sec = pack.get("security") or {}
    sec_score = sec.get("overall_risk_score")
    if sec_score is not None:
        if sec_score >= 76:
            flags.append(Flag("security_scan_critical", "high",
                              "Security scan: critical risk",
                              f"CoinMarketCap's security scan scores this "
                              f"token {sec_score:.0f}/100 risk "
                              f"({sec.get('risk_level') or 'critical'})."))
        elif sec_score >= 51:
            flags.append(Flag("security_scan_high", "medium",
                              "Security scan: elevated risk",
                              f"CoinMarketCap's security scan scores this "
                              f"token {sec_score:.0f}/100 risk "
                              f"({sec.get('risk_level') or 'high'})."))
        elif sec_score <= 25:
            positives.append(Positive("security_scan_low",
                                      "Security scan: low risk",
                                      f"CoinMarketCap's security scan scores "
                                      f"this token {sec_score:.0f}/100 risk."))
    if sec.get("can_blacklist") is True:
        flags.append(Flag("blacklist_power", "medium", "Blacklist power retained",
                          "The contract owner can blacklist wallet addresses."))
    if sec.get("can_pause") is True:
        flags.append(Flag("pause_power", "medium", "Pause power retained",
                          "The contract owner can pause trading/transfers."))
    if sec.get("has_high_tax") is True:
        buy_tax, sell_tax = sec.get("buy_tax_percent"), sec.get("sell_tax_percent")
        tax_bits = []
        if buy_tax is not None:
            tax_bits.append(f"buy tax {buy_tax:.1f}%")
        if sell_tax is not None:
            tax_bits.append(f"sell tax {sell_tax:.1f}%")
        flags.append(Flag("high_tax", "medium", "High trading tax",
                          "Security scan reports a high trading tax"
                          + (f" ({', '.join(tax_bits)})." if tax_bits else ".")))
    if sec.get("liquidity_locked") is False:
        flags.append(Flag("liquidity_not_locked", "low", "Liquidity not locked",
                          "The security scan reports pool liquidity is not "
                          "locked, so it can be withdrawn by its provider."))

    # --- pool structure ------------------------------------------------------
    share = derived.get("top_pool_liquidity_share_pct")
    if share is not None and pack.get("pool_count", 0) > 1 and share > 90:
        flags.append(Flag("single_pool", "medium", "Liquidity in one pool",
                          f"One pool holds {share:.0f}% of all liquidity."))
    coin = pack.get("coin") or {}
    if coin.get("id"):
        rank = coin.get("market_cap_rank")
        rank_text = f", ranked #{rank} by market cap" if rank else ""
        positives.append(Positive("cmc_listed", "Listed on CoinMarketCap",
                                  f"CoinMarketCap asset id {coin['id']}{rank_text}."))
    if info.get("websites"):
        positives.append(Positive("has_website", "Project website listed",
                                  f"{info['websites'][0]}"))

    score = min(sum(f.points for f in flags), 100)
    return ScoreResult(
        risk_score=score,
        grade=_grade(score),
        flags=sorted(flags, key=lambda f: -f.points),
        positives=positives,
        derived=derived,
    )
