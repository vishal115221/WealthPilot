"""Temporary Telegram connectivity smoke test for WealthPilot.

Run from the repository root:
    python scripts/telegram_smoke_test.py

This script only replies to /start with a connectivity confirmation. It does not
read trading proposals, approve/reject trades, or call any broker/execution API.
Stop it with Ctrl+C after confirming the bot responds.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any

import requests
from dotenv import load_dotenv

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

TOKEN = os.getenv("WEALTHPILOT_TELEGRAM_BOT_TOKEN", "").strip()
API_BASE = f"https://api.telegram.org/bot{TOKEN}" if TOKEN else ""
CONNECT_TIMEOUT_SECONDS = 10
LONG_POLL_SECONDS = 25
REQUEST_TIMEOUT_SECONDS = LONG_POLL_SECONDS + 15
RETRY_DELAY_SECONDS = 3

SESSION = requests.Session()


class TelegramAPIError(RuntimeError):
    """Raised when Telegram returns an unsuccessful API response."""


def telegram_call(method: str, **payload: Any) -> Any:
    """Call a Telegram Bot API method without ever printing the bot token."""
    try:
        response = SESSION.post(
            f"{API_BASE}/{method}",
            json=payload,
            timeout=(CONNECT_TIMEOUT_SECONDS, REQUEST_TIMEOUT_SECONDS),
        )
        response.raise_for_status()
        body = response.json()
    except requests.RequestException as exc:
        raise TelegramAPIError(
            f"Network error while calling Telegram method {method}: {exc}"
        ) from exc
    except ValueError as exc:
        raise TelegramAPIError(
            f"Telegram returned an invalid response for {method}."
        ) from exc

    if not body.get("ok"):
        raise TelegramAPIError(
            f"Telegram API error for {method}: "
            f"{body.get('description', 'Unknown error')}"
        )
    return body.get("result")


def main() -> int:
    if not TOKEN:
        print(
            "ERROR: WEALTHPILOT_TELEGRAM_BOT_TOKEN was not found in the "
            "repository .env file.",
            file=sys.stderr,
        )
        return 1

    try:
        bot = telegram_call("getMe")
        print(f"Connected to Telegram bot @{bot.get('username', 'unknown')}.")

        webhook = telegram_call("getWebhookInfo")
        if webhook.get("url"):
            print(
                "STOP: This bot has a webhook configured. "
                "This smoke test uses polling and will not delete or change "
                "the webhook. Resolve the webhook configuration first.",
                file=sys.stderr,
            )
            return 2

        print("Waiting for /start. Send /start to your bot in Telegram.")
        print("This is a connectivity test only; no trading actions are enabled.")
        offset: int | None = None

        while True:
            payload: dict[str, Any] = {
                "timeout": LONG_POLL_SECONDS,
                "allowed_updates": ["message"],
            }
            if offset is not None:
                payload["offset"] = offset

            try:
                updates = telegram_call("getUpdates", **payload)
            except TelegramAPIError as exc:
                print(f"Telegram polling error: {exc}", file=sys.stderr)
                time.sleep(RETRY_DELAY_SECONDS)
                continue

            for update in updates or []:
                offset = int(update["update_id"]) + 1
                message = update.get("message") or {}
                text = (message.get("text") or "").strip()
                chat = message.get("chat") or {}
                chat_id = chat.get("id")

                if not text or chat_id is None:
                    continue

                if text.casefold() == "/start" or text.casefold().startswith("/start@"):
                    # Chat ID is intentionally printed locally for later
                    # allowlist configuration; the bot token is never printed.
                    print(f"Received /start. Telegram chat ID: {chat_id}")
                    try:
                        telegram_call(
                            "sendMessage",
                            chat_id=chat_id,
                            text=(
                                "WealthPilot Telegram connection successful!\n\n"
                                "This is a connectivity test only. No trading "
                                "actions, approvals, or broker orders are enabled."
                            ),
                        )
                        print("Connectivity confirmation sent.")
                    except TelegramAPIError as exc:
                        print(f"Could not send confirmation: {exc}", file=sys.stderr)

    except TelegramAPIError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nTelegram smoke test stopped.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
