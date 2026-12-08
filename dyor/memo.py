"""Memo generation for DYOR.

Design rule (the whole point of the product): every number printed in a
memo is formatted from the fetched data pack or the scoring output. The
narrative is assembled from templates driven by those same structures, so
there is no path by which a figure can be invented.

`MemoWriter` is the plug-in interface: a future `LLMMemoWriter` can take
the same (pack, score) pair and phrase the sections with an LLM, as long
as it injects numbers from the pack rather than generating them.
`TemplateMemoWriter` is the deterministic writer used today.
"""

from __future__ import annotations

from typing import Optional, Protocol

from .scoring import ScoreResult


class MemoWriter(Protocol):
    def write(self, pack: dict, score: ScoreResult) -> str:
        """Render a full due-diligence memo as Markdown text."""
        ...


# -- formatting helpers (numbers only ever come from the pack) --------------

def _usd(value: Optional[float], digits: int = 0) -> str:
    if value is None:
        return "n/a"
    if value != 0 and abs(value) < 0.01:
        return f"${value:,.6f}"
    return f"${value:,.{digits}f}"


def _num(value: Optional[float], digits: int = 1) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.{digits}f}"


def _pct(value: Optional[float], digits: int = 1) -> str:
    if value is None:
        return "n/a"
    return f"{value:+,.{digits}f}%" if digits else f"{value:,.0f}%"


def _age_text(age_days: Optional[float]) -> str:
    if age_days is None:
        return "n/a"
    if age_days < 1:
        return f"{age_days * 24:.0f} hours"
    if age_days < 30:
        return f"{age_days:.1f} days"
    if age_days < 365:
        return f"{age_days / 30.44:.1f} months"
    return f"{age_days / 365.25:.1f} years"


class TemplateMemoWriter:
    """Deterministic, template-driven memo writer (no LLM involved)."""

    def write(self, pack: dict, score: ScoreResult) -> str:
        t, info = pack["token"], pack["info"]
        d = score.derived
        name = t.get("name") or "Unknown token"
        symbol = t.get("symbol") or "?"
        lines: list[str] = []

        lines.append(f"# DYOR Report — {name} ({symbol})")
        lines.append("")
        lines.append(f"- **Mint:** `{pack['mint']}`")
        lines.append(f"- **Network:** Solana")
        lines.append(f"- **Data as of:** {pack['fetched_at']} (UTC)")
        lines.append("")

        # Verdict ------------------------------------------------------------
        lines.append("## Verdict")
        lines.append("")
        lines.append(
            f"**Risk grade: {score.grade}** (risk score {score.risk_score}/100, "
            f"{len(score.flags)} flag(s) fired)"
        )
        lines.append("")
        lines.append(self._verdict_sentence(pack, score))
        lines.append("")

        # Key numbers ---------------------------------------------------------
        lines.append("## Key numbers")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("|---|---|")
        lines.append(f"| Price | {_usd(t.get('price_usd'), 6 if (t.get('price_usd') or 0) < 1 else 4)} |")
        lines.append(f"| FDV | {_usd(t.get('fdv_usd'))} |")
        lines.append(f"| Market cap | {_usd(t.get('market_cap_usd'))} |")
        lines.append(f"| Total DEX liquidity | {_usd(t.get('total_reserve_in_usd'))} |")
        liq_pct = d.get('liquidity_fdv_pct')
        lines.append(f"| Liquidity / FDV | {(_num(liq_pct, 2) + '%') if liq_pct is not None else 'n/a'} |")
        lines.append(f"| 24h volume | {_usd(t.get('volume_usd_h24'))} |")
        vr = d.get("volume_fdv_ratio")
        lines.append(f"| 24h volume / FDV | {('%.2fx' % vr) if vr is not None else 'n/a'} |")
        lines.append(f"| 24h price change | {_pct(t.get('price_change_h24'))} |")
        lines.append(f"| Holders | {('{:,}'.format(info['holder_count'])) if info.get('holder_count') is not None else 'n/a'} |")
        if info.get("dist_top_10") is not None:
            lines.append(f"| Top 10 holders | {_num(info.get('dist_top_10'))}% of supply |")
        if info.get("dist_top_25") is not None:
            lines.append(f"| Top 25 holders | {_num(info.get('dist_top_25'))}% of supply |")
        lines.append(f"| Pools tracked | {pack.get('pool_count', 0)} |")
        age_label = ("Earliest pool age" if pack.get("age_source") == "pool_created_at"
                     else "Market age (CMC tracking start)")
        lines.append(f"| {age_label} | {_age_text(d.get('age_days'))} |")
        sec = pack.get("security") or {}
        if sec.get("overall_risk_score") is not None:
            lines.append(f"| CMC security risk score | {_num(sec.get('overall_risk_score'), 0)}/100 "
                         f"({sec.get('risk_level') or 'unrated'}) |")
        top_pool = pack.get("top_pool")
        if top_pool:
            lines.append(
                f"| Largest pool | {top_pool.get('name') or 'n/a'} "
                f"({top_pool.get('dex') or 'unknown DEX'}), "
                f"{_usd(top_pool.get('reserve_in_usd'))} liquidity, "
                f"{_num(d.get('top_pool_liquidity_share_pct'), 0)}% of total |"
            )
        coin = pack.get("coin")
        if coin:
            lines.append(f"| CoinMarketCap rank | {coin.get('market_cap_rank') or 'n/a'} |")
            if coin.get("ath_change_percentage") is not None:
                lines.append(
                    f"| vs all-time high | {_pct(coin['ath_change_percentage'])} "
                    f"(ATH {_usd(coin.get('ath_usd'), 4)}) |"
                )
        lines.append("")
        if pack.get("pool_aggregated_fields"):
            lines.append(
                "_Note: token-level aggregates were not yet published by the API "
                f"for this token, so {', '.join(pack['pool_aggregated_fields'])} "
                "above are summed from the individual pool records._"
            )
            lines.append("")

        # Red flags ------------------------------------------------------------
        lines.append("## Red flags")
        lines.append("")
        if score.flags:
            for f in score.flags:
                lines.append(f"- **[{f.severity.upper()}] {f.title}** — {f.detail}")
        else:
            lines.append("- None of the deterministic checks fired on the available data.")
        lines.append("")

        # Positive signals -------------------------------------------------------
        lines.append("## Positive signals")
        lines.append("")
        if score.positives:
            for p in score.positives:
                lines.append(f"- **{p.title}** — {p.detail}")
        else:
            lines.append("- None recorded from the available data.")
        lines.append("")

        # What would change this verdict -----------------------------------------
        lines.append("## What would change this verdict")
        lines.append("")
        changes = self._what_would_change(pack, score)
        if changes:
            for c in changes:
                lines.append(f"- {c}")
        else:
            lines.append("- The grade is already at the lowest risk band; it would "
                         "worsen if liquidity thins, holder concentration rises, "
                         "or trading dries up.")
        lines.append("")

        # Honest limits -----------------------------------------------------------
        lines.append("## What this report cannot tell you")
        lines.append("")
        lines.append("- CoinMarketCap's data does not include a full contract "
                     "audit, team identity, or vesting schedules.")
        if info.get("mint_authority") is None and info.get("freeze_authority") is None:
            lines.append("- Mint/freeze authority status was not reported by the API "
                         "for this token, so supply-inflation and account-freeze risk "
                         "could not be scored here — check the mint on a Solana explorer.")
        if not pack.get("security"):
            lines.append("- CoinMarketCap's security scan returned no record for "
                         "this mint (its third-party security coverage is "
                         "EVM-oriented and Solana fields can be empty), so "
                         "mint/pause/blacklist powers and honeypot status "
                         "could not be scored here.")
        if pack.get("top_holders") is None:
            lines.append("- The individual top-holder list was unavailable from "
                         "the CoinMarketCap DEX API for this token; any "
                         "concentration figures above come from the security "
                         "scan's holder analysis instead.")
        for gap in pack.get("unavailable", []):
            lines.append(f"- Not available from this API: {gap}")
        for err in pack.get("errors", []):
            lines.append(f"- Data gap: {err}")
        lines.append("")

        # Sources ------------------------------------------------------------------
        lines.append("## Sources")
        lines.append("")
        lines.append("- CoinMarketCap DEX API calls behind this report: "
                     "`GET /v1/dex/token`, `GET /v1/dex/token/pools`, "
                     "`GET /v1/dex/holders/count`, `POST /v1/dex/holders/list`, "
                     "`GET /v1/dex/security/detail`"
                     + (", `GET /v2/cryptocurrency/info`, "
                        "`GET /v3/cryptocurrency/quotes/latest`"
                        if pack.get("coin") else "")
                     + f" — network solana, contract {pack['mint']}")
        coin = pack.get("coin") or {}
        if coin.get("slug"):
            lines.append(f"- CoinMarketCap coin page: https://coinmarketcap.com/currencies/{coin['slug']}")
        lines.append(f"- Solana explorer: https://solscan.io/token/{pack['mint']}")
        lines.append("")
        lines.append("---")
        lines.append("Data by CoinMarketCap API. Generated by DYOR, a due-diligence "
                     "agent — not financial advice.")
        return "\n".join(lines) + "\n"

    # -- templated narrative pieces -------------------------------------------

    def _verdict_sentence(self, pack: dict, score: ScoreResult) -> str:
        t = pack["token"]
        name = t.get("name") or "This token"
        if not score.flags:
            return (f"{name} passes every deterministic check DYOR runs on the "
                    "available CoinMarketCap data. That is not a guarantee of safety — "
                    "it means the measurable basics (liquidity, distribution, "
                    "trading activity) look sound right now.")
        top = score.flags[0]
        extra = ""
        if len(score.flags) > 1:
            extra = f" The next most serious issue: {score.flags[1].title.lower()}."
        return (f"The dominant concern is: {top.title.lower()} — {top.detail}{extra} "
                "Read the red flags below before forming any view.")

    def _what_would_change(self, pack: dict, score: ScoreResult) -> list[str]:
        info = pack["info"]
        d = score.derived
        out: list[str] = []
        codes = {f.code for f in score.flags}
        if "holder_concentration" in codes and info.get("dist_top_10") is not None:
            out.append(f"Holder concentration: risk drops a band if the top-10 share "
                       f"falls from {info['dist_top_10']:.1f}% to below 15%.")
        if codes & {"thin_liquidity", "low_liquidity_ratio"}:
            liq = pack["token"].get("total_reserve_in_usd")
            out.append(f"Liquidity: risk drops if total DEX liquidity grows well "
                       f"above the current {_usd(liq)} and stays there.")
        if codes & {"brand_new", "very_young", "young"}:
            out.append("Age: a market that survives its first weeks with liquidity "
                       "intact loses the newness flags automatically.")
        if codes & {"dead_volume", "low_volume"}:
            out.append("Trading: sustained real volume (not a single spike) would "
                       "clear the inactivity flags.")
        if "extreme_churn" in codes:
            out.append("Volume: churn back near or below 1x FDV per day would clear "
                       "the wash-trading-pattern flag.")
        if "sell_pressure" in codes:
            out.append("Order flow: a buy/sell balance closer to even in the top "
                       "pool would clear the sell-pressure flag.")
        if codes & {"extreme_move", "big_move"}:
            out.append("Volatility: several days of smaller daily moves would clear "
                       "the price-move flags.")
        if codes & {"mint_authority", "freeze_authority"}:
            out.append("Authorities: revoking the mint/freeze authority would remove "
                       "those flags entirely.")
        return out
