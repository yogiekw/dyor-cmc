"""Telegram Bot API client for DYOR.

Authenticates through the registered Muse connection ``custom.telegram-bot``.
The bot token lives only in that connection. This module asks
``dynamic_credentials`` for an ``hsurr:`` surrogate and builds each request
URL with the token in the path (``https://api.telegram.org/bot<TOKEN>/METHOD``)
using the registered placement ``/bot{}``. Muse swaps the surrogate for
the real token on approved egress to ``api.telegram.org``.

The token and any URL containing it (or its surrogate) must never be logged,
printed or stored. Errors raised here carry only Telegram's error code and
description, never the request URL.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import (  # noqa: E402
    DynamicCredentialError,
    dynamic_credential_entry,
    ensure_allowed_url,
    read_json_response,
)

CONNECTOR = "custom.telegram-bot"
ALLOWED_HOSTS = ["api.telegram.org"]
_URL_TEMPLATE = "https://api.telegram.org/bot{}/"


def _url_with_token(url_template: str) -> str:
    """Build a Bot API URL with the credential surrogate in the path.

    NOTE: ``url_with_surrogate_path_segment`` from dynamic_credentials
    percent-encodes the surrogate with ``safe=\"\"``, turning the
    ``hsurr:`` prefix into ``hsurr%3A`` — the swap layer then does not
    recognise it and Telegram receives the surrogate itself as the token
    (404 Not Found). Quoting with ``safe=\":\"`` keeps the prefix literal
    and the swap works. Verified live 3 Dec 2026 (getMe OK).
    """
    import urllib.parse

    ensure_allowed_url(url_template, ALLOWED_HOSTS)
    entry = dynamic_credential_entry(CONNECTOR, "access_token")
    placement = entry.get("placement")
    if not (isinstance(placement, dict) and "url_path_segment" in placement):
        raise DynamicCredentialError(f"credential is not url_path_segment: {placement!r}")
    surrogate = urllib.parse.quote(str(entry["surrogate"]).strip(), safe=":")
    return url_template.replace("{}", surrogate, 1)

MAX_MESSAGE_CHARS = 3900


class TelegramError(RuntimeError):
    """A Telegram API or transport failure, with no URL or token attached."""

    def __init__(self, message: str, error_code: int | None = None):
        super().__init__(message)
        self.error_code = error_code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # noqa: D102
        raise TelegramError("Telegram API returned a redirect, which is refused")


_OPENER = urllib.request.build_opener(_NoRedirect())


def _api_call(method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
    """POST one Bot API method and return its ``result`` payload."""
    try:
        url = _url_with_token(_URL_TEMPLATE + method)
    except DynamicCredentialError as exc:
        raise TelegramError(f"could not load the Telegram credential: {exc}") from exc

    body = json.dumps(params or {}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            payload = read_json_response(response)
    except urllib.error.HTTPError as exc:
        description = f"HTTP {exc.code}"
        error_code = exc.code
        try:
            detail = json.loads(exc.read().decode("utf-8", errors="replace"))
            description = detail.get("description", description)
            error_code = detail.get("error_code", error_code)
        except (ValueError, OSError):
            pass
        raise TelegramError(f"Telegram API error: {description}", error_code) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise TelegramError(f"Telegram API unreachable: {exc.reason}") from exc

    if not payload.get("ok"):
        raise TelegramError(
            f"Telegram API error: {payload.get('description', 'unknown error')}",
            payload.get("error_code"),
        )
    return payload.get("result")


def get_me() -> dict:
    """Return the bot's own identity (id, first_name, username, ...)."""
    return _api_call("getMe", timeout=30.0)


def get_updates(offset: int | None = None, timeout: int = 30) -> list[dict]:
    """Long-poll for new updates. The HTTP timeout exceeds the poll timeout."""
    params: dict = {"timeout": timeout, "allowed_updates": ["message"]}
    if offset is not None:
        params["offset"] = offset
    return _api_call("getUpdates", params, timeout=timeout + 20.0)


def send_chat_action(chat_id: int, action: str = "typing") -> bool:
    """Show a chat action such as "typing" while a report is generated."""
    return bool(_api_call("sendChatAction", {"chat_id": chat_id, "action": action}))


def chunk_text(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split text into chunks of at most ``limit`` chars, preferring newlines."""
    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(rest[:cut])
        rest = rest[cut:].lstrip("\n")
    if rest:
        chunks.append(rest)
    return chunks


def send_message(chat_id: int, text: str) -> list[dict]:
    """Send a plain-text message, chunked to Telegram's size limit.

    No parse_mode is set. DYOR memos are Markdown source full of characters
    that break Telegram's Markdown parser, so they go out as plain text.
    """
    results = []
    for chunk in chunk_text(text):
        results.append(
            _api_call("sendMessage", {"chat_id": chat_id, "text": chunk}, timeout=30.0)
        )
    return results
