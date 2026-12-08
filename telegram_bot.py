#!/usr/bin/env python3
"""DYOR Telegram front-end.

Long-polls the DYOR bot (@dyorcheck_bot) and answers Solana token mint
addresses with a due-diligence memo built by ``dyor.build_report``.

Run as a user systemd service (dyor-bot). No secrets are read here: the
bot token lives in the registered ``custom.telegram-bot`` connection and
``dyor.tgclient`` handles it through a surrogate that is never logged.
"""

from __future__ import annotations

import re
import sys
import time

sys.path.insert(0, "/home/hatch/workspace/superteam/dyor-cmc")

from dyor import tgclient  # noqa: E402
from dyor.tgclient import TelegramError  # noqa: E402

# dyor.py (the CLI module with build_report) sits next to this file and
# shares its name with the dyor/ package, so load it by path.
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "dyor_cli", "/home/hatch/workspace/superteam/dyor-cmc/dyor.py"
)
_dyor_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_dyor_cli)
build_report = _dyor_cli.build_report

MINT_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")

USAGE = (
    "DYOR — Solana token due diligence\n"
    "\n"
    "Send me a Solana token mint address and I will reply with a risk memo: "
    "holder concentration, liquidity, market age, contract powers and a "
    "0-100 risk score. Every number comes from live CoinMarketCap API "
    "data — nothing is made up.\n"
    "\n"
    "Example mint (USDC):\n"
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v\n"
    "\n"
    "Data by CoinMarketCap API. Not financial advice — DYOR."
)


def log(msg: str) -> None:
    print(f"[dyor-bot] {msg}", flush=True)


def handle_message(msg: dict) -> None:
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return
    text = (msg.get("text") or "").strip()
    if not text:
        tgclient.send_message(chat_id, "Send me a Solana token mint address (text) and I will check it.")
        return
    if text.startswith("/start") or text.startswith("/help"):
        tgclient.send_message(chat_id, USAGE)
        return
    match = MINT_RE.search(text)
    if not match:
        tgclient.send_message(
            chat_id,
            "That does not look like a Solana mint address. "
            "Send a base58 address (32-44 characters), or /start for help.",
        )
        return
    mint = match.group(0)
    log(f"report requested chat={chat_id} mint={mint}")
    try:
        tgclient.send_chat_action(chat_id, "typing")
        memo = build_report(mint)
    except Exception as exc:  # keep the loop alive on any data failure
        log(f"report failed mint={mint}: {type(exc).__name__}: {exc}")
        tgclient.send_message(
            chat_id,
            "Sorry — I could not build a report for that mint right now. "
            "The token may be unknown to CoinMarketCap, or the data "
            "source is busy. Try again in a minute, or check a different mint.",
        )
        return
    tgclient.send_message(chat_id, memo)
    log(f"report sent chat={chat_id} mint={mint} chars={len(memo)}")


def main() -> int:
    me = tgclient.get_me()
    log(f"started as @{me.get('username')} (id {me.get('id')})")
    offset: int | None = None
    backoff = 2.0
    while True:
        try:
            updates = tgclient.get_updates(offset=offset, timeout=30)
            backoff = 2.0
        except TelegramError as exc:
            log(f"poll error: {exc}; retrying in {backoff:.0f}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60.0)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            msg = update.get("message")
            if msg:
                try:
                    handle_message(msg)
                except TelegramError as exc:
                    log(f"handle error: {exc}")
                except Exception as exc:  # never let one message kill the loop
                    log(f"unexpected handle error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
