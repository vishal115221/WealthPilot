"""WealthPilot Telegram approval bot with explicit Paper-only execution.

Configuration in the repository-root .env:
    WEALTHPILOT_TELEGRAM_BOT_TOKEN=...
    WEALTHPILOT_TELEGRAM_ALLOWED_CHAT_ID=...
    WEALTHPILOT_TELEGRAM_POLL_SECONDS=3

Run:
    python -m trading_modes.telegram_bot

Approving a proposal records consent and immediately attempts execution through
the existing Paper-only execution services. Fresh quotes, risk, capabilities,
operating mode, kill switches and duplicate-execution checks remain mandatory.
This bot never places, modifies or cancels live broker orders.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

from trading_modes.trade_approval import (
    decide_trade_proposal,
    list_pending_notifications,
    list_trade_proposals,
    mark_notification_delivered,
)
from trading_modes.derivative_trade_approval import (
    decide_derivative_trade_proposal,
    execute_approved_derivative_paper_proposal,
    list_derivative_trade_proposals,
)

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

TOKEN = os.getenv("WEALTHPILOT_TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_CHAT_ID = os.getenv("WEALTHPILOT_TELEGRAM_ALLOWED_CHAT_ID", "").strip()
POLL_SECONDS = int(os.getenv("WEALTHPILOT_TELEGRAM_POLL_SECONDS", "3"))
STATE_DB = ROOT / "data" / "telegram_bot_state.db"
API = f"https://api.telegram.org/bot{TOKEN}" if TOKEN else ""
SESSION = requests.Session()
CALLBACK_TTL_SECONDS = 24 * 60 * 60


class BotError(RuntimeError):
    pass


def _api(method: str, **payload: Any) -> Any:
    response = SESSION.post(
        f"{API}/{method}", json=payload, timeout=(10, 40)
    )
    response.raise_for_status()
    body = response.json()
    if not body.get("ok"):
        raise BotError(body.get("description", f"Telegram {method} failed"))
    return body.get("result")


def _connect() -> sqlite3.Connection:
    STATE_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(STATE_DB, timeout=10)
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS telegram_callbacks (
            token TEXT PRIMARY KEY,
            proposal_type TEXT NOT NULL,
            proposal_id TEXT NOT NULL,
            decision TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            consumed_at INTEGER
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS telegram_notified_proposals (
            proposal_type TEXT NOT NULL,
            proposal_id TEXT NOT NULL,
            notified_at INTEGER NOT NULL,
            PRIMARY KEY (proposal_type, proposal_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS telegram_notification_delivery (
            notification_key TEXT PRIMARY KEY,
            claimed_at INTEGER NOT NULL,
            delivered_at INTEGER
        )
    """)
    return conn


def _claim_notification(notification_key: str, *, lease_seconds: int = 300) -> bool:
    """Atomically claim a notification; expired claims recover after a crash."""
    now = int(time.time())
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT claimed_at, delivered_at FROM telegram_notification_delivery WHERE notification_key=?",
            (notification_key,),
        ).fetchone()
        if row and row[1] is not None:
            return False
        if row and now - row[0] < lease_seconds:
            return False
        conn.execute(
            "INSERT INTO telegram_notification_delivery(notification_key,claimed_at,delivered_at) "
            "VALUES(?,?,NULL) ON CONFLICT(notification_key) DO UPDATE SET "
            "claimed_at=excluded.claimed_at WHERE delivered_at IS NULL",
            (notification_key, now),
        )
        return True


def _mark_notification_delivered(notification_key: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE telegram_notification_delivery SET delivered_at=? "
            "WHERE notification_key=? AND delivered_at IS NULL",
            (int(time.time()), notification_key),
        )


def _authorized(update: dict) -> bool:
    message = update.get("message") or {}
    callback = update.get("callback_query") or {}
    sender = callback.get("from") or message.get("from") or {}
    chat = (message.get("chat") or {}) if message else (
        (callback.get("message") or {}).get("chat") or {}
    )
    return (
        bool(ALLOWED_CHAT_ID)
        and str(sender.get("id", "")) == ALLOWED_CHAT_ID
        and str(chat.get("id", "")) == ALLOWED_CHAT_ID
    )


def _short(value: Any, limit: int = 500) -> str:
    text = str(value if value is not None else "—")
    return text[:limit]


def _proposal_message(proposal_type: str, item: dict) -> tuple[str, list]:
    p = item["proposal"]
    proposal_id = item["proposal_id"]
    if proposal_type == "cash":
        title = f"{p.get('symbol')} · NSE {p.get('instrument_type')}"
        detail = (
            f"Direction: {p.get('direction')}\n"
            f"Horizon: {p.get('horizon')}\n"
            f"Entry: {p.get('entry')} | Stop: {p.get('stop_loss')} | Target: {p.get('target')}\n"
            f"Quantity: {p.get('quantity')} | Max loss: ₹{p.get('max_loss_inr')}\n"
            f"Score: {p.get('score')}/100"
        )
    else:
        title = f"{p.get('symbol')} · NFO {p.get('instrument_kind')}"
        detail = (
            f"Underlying: {p.get('underlying')}\n"
            f"Strategy: {p.get('strategy')} | Holding: {p.get('holding_style')}\n"
            f"Lots: {p.get('lots')} | Stop: {p.get('stop_price')}\n"
            f"Data source: {p.get('data_source')}"
        )
    token_approve = _store_callback(proposal_type, proposal_id, "APPROVE")
    token_reject = _store_callback(proposal_type, proposal_id, "REJECT")
    text = (
        f"WEALTHPILOT PAPER PROPOSAL\n\n{title}\n{detail}\n\n"
        f"Proposal: {proposal_id[:12]}…\n"
        "Research proposal only. Approval attempts Paper execution after fresh quote and risk checks; rejection creates no order."
    )
    keyboard = [[
        {"text": "Approve", "callback_data": f"a:{token_approve}"},
        {"text": "Reject", "callback_data": f"r:{token_reject}"},
    ]]
    return text, keyboard


def _store_callback(proposal_type: str, proposal_id: str, decision: str) -> str:
    token = secrets.token_urlsafe(9)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO telegram_callbacks(token,proposal_type,proposal_id,decision,created_at) "
            "VALUES(?,?,?,?,?)",
            (token, proposal_type, proposal_id, decision, int(time.time())),
        )
    return token


def _claim_callback(data: str, *, consume: bool = True) -> dict:
    """Validate a callback and optionally consume its one-time token.

    Decision callbacks defer consumption until the approval database confirms
    the decision. Execution-retry callbacks remain consumed before execution.
    """
    if len(data) < 4 or data[1] != ":" or data[0] not in {"a", "r", "e"}:
        raise BotError("Invalid approval button.")

    token = data[2:]
    expected_action = {"a": "APPROVE", "r": "REJECT", "e": "EXECUTE"}[data[0]]
    expired = False
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM telegram_callbacks WHERE token=?", (token,)
        ).fetchone()
        if row is None or row["consumed_at"] is not None:
            raise BotError("This approval link is invalid or already used.")
        if row["decision"] != expected_action:
            raise BotError("Button action does not match its server record.")
        if int(time.time()) - row["created_at"] > CALLBACK_TTL_SECONDS:
            conn.execute(
                "UPDATE telegram_callbacks SET consumed_at=? "
                "WHERE token=? AND consumed_at IS NULL",
                (int(time.time()), token),
            )
            expired = True
        elif consume:
            claimed = conn.execute(
                "UPDATE telegram_callbacks SET consumed_at=? "
                "WHERE token=? AND consumed_at IS NULL",
                (int(time.time()), token),
            )
            if claimed.rowcount != 1:
                raise BotError("This proposal decision was already processed.")
        conn.commit()

    if expired:
        raise BotError("This proposal button has expired.")
    return dict(row)


def _consume_callback(token: str) -> None:
    """Consume a validated decision callback after its decision is durable."""
    with _connect() as conn:
        claimed = conn.execute(
            "UPDATE telegram_callbacks SET consumed_at=? "
            "WHERE token=? AND consumed_at IS NULL",
            (int(time.time()), token),
        )
        if claimed.rowcount != 1:
            raise BotError("This proposal decision was already processed.")


def _record_telegram_decision(proposal_type: str, proposal_id: str, decision: str) -> dict:
    """Persist a decision, treating an identical prior decision as success."""
    actor = f"telegram:{ALLOWED_CHAT_ID}"
    reason = "Decision submitted through authorized Telegram bot."
    expected_state = "APPROVED" if decision == "APPROVE" else "REJECTED"
    decide = (
        decide_trade_proposal if proposal_type == "cash"
        else decide_derivative_trade_proposal if proposal_type == "derivative"
        else None
    )
    if decide is None:
        raise BotError("Unsupported proposal type.")

    try:
        return decide(
            proposal_id, decision, decided_by=actor, reason=reason,
        )
    except RuntimeError:
        # A callback may be replayed after the database committed but before
        # Telegram received the acknowledgement. Only the same stored decision
        # is idempotently accepted; an opposite decision remains rejected.
        if proposal_type == "cash":
            rows = list_trade_proposals(state=None, limit=500)
        else:
            rows = list_derivative_trade_proposals(state=None, limit=500)
        existing = next(
            (item for item in rows if item["proposal_id"] == proposal_id), None
        )
        if existing and existing["state"] == expected_state:
            return {"proposal_id": proposal_id, "state": expected_state,
                    "execution_performed": False, "idempotent": True}
        raise


def _send_proposal(proposal_type: str, item: dict) -> None:
    text, keyboard = _proposal_message(proposal_type, item)
    _api(
        "sendMessage",
        chat_id=int(ALLOWED_CHAT_ID),
        text=text,
        reply_markup={"inline_keyboard": keyboard},
    )


def _notify_pending() -> None:
    # Cash events use the approval outbox plus a local atomic delivery lease.
    for event in list_pending_notifications(limit=50):
        delivery_key = f"cash:{event['id']}"
        if not _claim_notification(delivery_key):
            continue
        try:
            if event["event_type"] != "TRADE_PROPOSAL_PENDING":
                payload = json.loads(event["payload_json"])
                message = (
                    f"WealthPilot update: {payload.get('state') or event['event_type']}\\n"
                    f"Proposal: {event['proposal_id'][:12]}…"
                )
                _api("sendMessage", chat_id=int(ALLOWED_CHAT_ID), text=message)
            else:
                proposal_id = event["proposal_id"]
                items = list_trade_proposals(state="PENDING", limit=500)
                item = next((x for x in items if x["proposal_id"] == proposal_id), None)
                if item:
                    _send_proposal("cash", item)
            mark_notification_delivered(event["id"])
            _mark_notification_delivered(delivery_key)
        except Exception as exc:
            print(f"Cash Telegram notification retry: {type(exc).__name__}: {exc}")

    # Derivative proposals have no source outbox; combine the durable legacy
    # marker with a cross-process lease and recoverable delivery record.
    try:
        pending = list_derivative_trade_proposals(state="PENDING", limit=500)
        with _connect() as conn:
            already = {
                row[0] for row in conn.execute(
                    "SELECT proposal_id FROM telegram_notified_proposals WHERE proposal_type='derivative'"
                )
            }
        for item in pending:
            proposal_id = item["proposal_id"]
            if proposal_id in already:
                continue
            delivery_key = f"derivative:{proposal_id}"
            if not _claim_notification(delivery_key):
                continue
            _send_proposal("derivative", item)
            with _connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO telegram_notified_proposals "
                    "(proposal_type,proposal_id,notified_at) VALUES('derivative',?,?)",
                    (proposal_id, int(time.time())),
                )
            _mark_notification_delivered(delivery_key)
    except Exception as exc:
        print(f"Derivative proposal notification retry: {type(exc).__name__}: {exc}")


def _execute_approved(proposal_type: str, proposal_id: str) -> dict:
    """Execute an approved proposal through the shared Paper-only gateway."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from data.providers.zerodha_provider import ZerodhaMarketDataProvider
    from trading_modes.execution_gateway import (
        ExecutionGateway,
        ExecutionMode,
        ExecutionRequest,
    )
    from trading_modes.paper_proposal_adapter import PaperProposalAdapter

    if proposal_type not in {"cash", "derivative"}:
        raise RuntimeError("Unsupported proposal type; Paper execution blocked.")

    provider = ZerodhaMarketDataProvider()
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    request = ExecutionRequest(
        proposal_id=proposal_id,
        asset_class="CASH" if proposal_type == "cash" else "DERIVATIVE",
        context={"provider": provider, "now": now},
    )
    gateway = ExecutionGateway(paper_adapter=PaperProposalAdapter())
    return gateway.execute(ExecutionMode.PAPER, request)


def _retry_button(proposal_type: str, proposal_id: str) -> dict:
    token = _store_callback(proposal_type, proposal_id, "EXECUTE")
    return {"inline_keyboard": [[{"text": "Retry Paper execution", "callback_data": f"e:{token}"}]]}


def _execution_summary(result: dict) -> str:
    return (
        "PAPER ORDER FILLED\n"
        f"Order ID: {result.get('order_id')}\n"
        f"Symbol: {result.get('symbol', result.get('instrument', '—'))}\n"
        f"Quantity: {result.get('quantity', result.get('lots', '—'))}\n"
        f"Fill price: {result.get('fill_price', result.get('price', '—'))}\n"
        "Simulated Paper fill only. No broker order was sent."
    )


def _handle_callback(update: dict) -> None:
    callback = update.get("callback_query") or {}
    callback_id = callback.get("id")
    data = callback.get("data", "")
    try:
        if not _authorized(update):
            _api("answerCallbackQuery", callback_query_id=callback_id,
                 text="Unauthorized Telegram account.", show_alert=True)
            return
        action_hint = data[:1] if isinstance(data, str) else ""
        row = _claim_callback(data, consume=action_hint == "e")
        action = row["decision"]
        msg = callback.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        message_id = msg.get("message_id")

        if action in {"APPROVE", "REJECT"}:
            result = _record_telegram_decision(
                row["proposal_type"], row["proposal_id"], action
            )
            _consume_callback(row["token"])
            state = result["state"]
            if state == "REJECTED":
                _api("answerCallbackQuery", callback_query_id=callback_id,
                     text="Proposal rejected.")
                if chat_id and message_id:
                    _api("editMessageReplyMarkup", chat_id=chat_id,
                         message_id=message_id, reply_markup={"inline_keyboard": []})
                    _api("sendMessage", chat_id=chat_id,
                         text="Proposal REJECTED. No Paper order was created.")
                return
        else:
            state = "APPROVED"

        _api("answerCallbackQuery", callback_query_id=callback_id,
             text="Approval recorded. Running Paper risk and execution checks.")
        try:
            execution = _execute_approved(row["proposal_type"], row["proposal_id"])
            reply_text = _execution_summary(execution)
            reply_markup = {"inline_keyboard": []}
        except Exception as exc:
            reply_text = (
                "APPROVAL RECORDED — PAPER EXECUTION BLOCKED\\n"
                f"Reason: {_short(exc, 700)}\\n\\n"
                "No successful Paper fill was confirmed. Correct the issue, then "
                "use the retry button. Live trading remains disabled."
            )
            reply_markup = _retry_button(row["proposal_type"], row["proposal_id"])

        if chat_id and message_id:
            _api("editMessageReplyMarkup", chat_id=chat_id,
                 message_id=message_id, reply_markup={"inline_keyboard": []})
            _api("sendMessage", chat_id=chat_id, text=reply_text,
                 reply_markup=reply_markup)
    except Exception as exc:
        try:
            _api("answerCallbackQuery", callback_query_id=callback_id,
                 text=_short(exc, 180), show_alert=True)
        except Exception:
            pass
        print(f"Telegram callback rejected: {type(exc).__name__}: {exc}")


def _handle_message(update: dict) -> None:
    message = update.get("message") or {}
    text = (message.get("text") or "").strip()
    chat_id = (message.get("chat") or {}).get("id")
    if not _authorized(update):
        if chat_id is not None:
            _api("sendMessage", chat_id=chat_id, text="This bot is private.")
        return
    if text.casefold() in {"/start", "/help"}:
        _api(
            "sendMessage", chat_id=int(ALLOWED_CHAT_ID),
            text=(
                "WealthPilot bot is connected.\n"
                "/pending - show pending Paper proposals\n"
                "Use the inline Approve/Reject buttons to record your decision. "
                "Approval immediately attempts Paper execution after fresh quote and risk checks."
            ),
        )
    elif text.casefold() == "/pending":
        cash = list_trade_proposals(state="PENDING", limit=50)
        derivatives = list_derivative_trade_proposals(state="PENDING", limit=50)
        if not cash and not derivatives:
            _api("sendMessage", chat_id=int(ALLOWED_CHAT_ID),
                 text="No pending Paper proposals.")
        for item in cash:
            _send_proposal("cash", item)
        for item in derivatives:
            _send_proposal("derivative", item)


def main() -> int:
    if not TOKEN:
        raise SystemExit("Missing WEALTHPILOT_TELEGRAM_BOT_TOKEN in .env")
    if not ALLOWED_CHAT_ID or not ALLOWED_CHAT_ID.isdigit():
        raise SystemExit("Set WEALTHPILOT_TELEGRAM_ALLOWED_CHAT_ID to your numeric Telegram chat ID in .env")
    if not 1 <= POLL_SECONDS <= 30:
        raise SystemExit("WEALTHPILOT_TELEGRAM_POLL_SECONDS must be between 1 and 30")

    bot = _api("getMe")
    webhook = _api("getWebhookInfo")
    if webhook.get("url"):
        raise SystemExit(
            "A Telegram webhook is configured. Polling will not start; "
            "the bot will not modify the webhook."
        )
    print(
        f"Connected as @{bot.get('username')}. Authorized chat allowlist is configured. "
        "Paper approvals only; no broker orders are sent by this bot."
    )
    offset = None
    while True:
        try:
            updates = _api(
                "getUpdates",
                offset=offset,
                timeout=20,
                allowed_updates=["message", "callback_query"],
            )
            for update in updates or []:
                # Telegram confirms updates when the next getUpdates call uses
                # a higher offset. Advance only after this update is handled;
                # otherwise a transient handler failure could silently discard it.
                if update.get("callback_query"):
                    _handle_callback(update)
                elif update.get("message"):
                    _handle_message(update)
                offset = int(update["update_id"]) + 1
            _notify_pending()
        except KeyboardInterrupt:
            print("\nWealthPilot Telegram bot stopped.")
            return 0
        except Exception as exc:
            print(f"Telegram bot loop error: {type(exc).__name__}: {exc}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
