"""Fail-closed paper execution for long NFO futures and options.

This engine consumes a caller-supplied, timestamped bid/ask quote snapshot. It
never connects to a broker and never sends broker orders. Fills use ask for
BUY and bid for SELL; missing/stale/wide quotes are rejected.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from paper_trading.ledger import DEFAULT_DB_PATH, _connect
from paper_trading.capital_reservations import active_reserved_paise
from paper_trading.derivative_ledger import (
    _money_paise, get_derivative_kill_switch,
)
from paper_trading.instrument_models import PaperInstrument
from config.capabilities import require_capabilities
from config.settings import settings
from trading_modes.operating_policy import (
    EntryPath, OperatingModeError, authorize_new_entry,
)
from trading_modes.runtime_settings import get_operating_mode


# Internal capability token: callers cannot authorize semi/fully automated
# entries by supplying booleans to the public order function.
_DERIVATIVE_ENTRY_AUTHORIZATION_TOKEN = object()


def _authorize_derivative_entry(*, side, entry_path, authorization_token, runtime_db_path=None):
    """Enforce the persisted operating mode at the derivative execution boundary."""
    if str(side).strip().upper() != "BUY":
        # Do not even consult the entry-mode store for exits: corrupted or
        # locked entry configuration must never prevent risk reduction.
        return {"authorized": True, "mode": "EXIT_ONLY", "entry_path": "RISK_REDUCING_EXIT"}
    kwargs = {} if runtime_db_path is None else {"db_path": runtime_db_path}
    mode = get_operating_mode(default=settings.operating_mode, **kwargs)
    if entry_path is EntryPath.MANUAL:
        authorize_new_entry(
            mode=mode, entry_path=EntryPath.MANUAL, explicit_user_action=True,
        )
        return {"authorized": True, "mode": mode, "entry_path": "MANUAL"}
    if authorization_token is not _DERIVATIVE_ENTRY_AUTHORIZATION_TOKEN:
        raise OperatingModeError(
            "Automated derivative entries must use the trusted approval or autonomous execution workflow."
        )
    if entry_path is EntryPath.APPROVAL:
        return authorize_new_entry(
            mode=mode, entry_path=EntryPath.APPROVAL, approval_verified=True,
        )
    if entry_path is EntryPath.AUTONOMOUS:
        raise OperatingModeError(
            "Autonomous derivative entries are locked until the trusted autonomous pipeline is implemented."
        )
    raise OperatingModeError("Unsupported automated derivative entry path; entry blocked.")


def _decimal(value, name):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{name} must be numeric.") from None
    if not result.is_finite():
        raise ValueError(f"{name} must be finite.")
    return result


def _paise(value):
    return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _validated_fill(instrument, side, quote, now, max_quote_age_seconds, max_spread_fraction):
    if not isinstance(quote, dict):
        raise ValueError("A timestamped bid/ask quote snapshot is required.")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    try:
        timestamp = datetime.fromisoformat(str(quote["timestamp"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        raise ValueError("Quote timestamp is missing or invalid.") from None
    if timestamp.tzinfo is None:
        raise ValueError("Quote timestamp must include a timezone.")
    age = (now.astimezone(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()
    if age < -2 or age > max_quote_age_seconds:
        raise ValueError("Derivative quote is stale or from the future.")
    bid = instrument.validate_price(quote.get("bid"))
    ask = instrument.validate_price(quote.get("ask"))
    if ask < bid:
        raise ValueError("Derivative quote ask cannot be below bid.")
    midpoint = (bid + ask) / Decimal("2")
    if midpoint <= 0 or (ask - bid) / midpoint > Decimal(str(max_spread_fraction)):
        raise ValueError("Derivative bid/ask spread exceeds the configured limit.")
    return ask if side == "BUY" else bid


def execute_derivative_paper_order(
    instrument: PaperInstrument, *, side, lots, quote, now,
    fee_rate=0.001, futures_margin_per_lot=None,
    max_quote_age_seconds=10, max_spread_fraction=0.02,
    strategy_version=None, stop_price=None, db_path=DEFAULT_DB_PATH,
    capability_db_path=None, entry_path=EntryPath.MANUAL,
    authorization_token=None, runtime_db_path=None, proposal_id=None,
    target_price=None,
):
    """Execute a simulated long-only NFO trade in one SQLite transaction.

    Futures margin is a caller-provided estimate, not an exchange margin quote.
    Options are long-premium only. No naked shorting or short futures.
    """
    if not isinstance(instrument, PaperInstrument) or instrument.kind == "CASH":
        raise ValueError("A validated NFO futures/options instrument is required.")
    if isinstance(entry_path, str):
        try:
            entry_path = EntryPath(entry_path.strip().upper())
        except ValueError:
            raise OperatingModeError("Unknown derivative entry path; entry blocked.") from None
    if not isinstance(entry_path, EntryPath):
        raise OperatingModeError("Unknown derivative entry path; entry blocked.")
    _authorize_derivative_entry(
        side=side, entry_path=entry_path,
        authorization_token=authorization_token, runtime_db_path=runtime_db_path,
    )
    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    # Closing/reducing an existing paper position must remain possible even
    # when new F&O entries are not PAPER_READY or the kill switch is active.
    if str(side).strip().upper() == "BUY":
        strategy_capability = "strategy.futures" if instrument.kind == "FUTURE" else "strategy.options"
        segment_capability = "segment.nfo_futures" if instrument.kind == "FUTURE" else "segment.nfo_options"
        require_capabilities(("trading.paper", segment_capability, strategy_capability), **capability_kwargs)
    else:
        require_capabilities(("trading.paper",), **capability_kwargs)
    side = str(side).strip().upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL.")
    quantity = instrument.validate_lot_quantity(lots)
    fee_fraction = _decimal(fee_rate, "fee_rate")
    if fee_fraction < 0 or fee_fraction >= 1:
        raise ValueError("fee_rate must be between 0 and 1.")
    if not isinstance(max_quote_age_seconds, int) or max_quote_age_seconds < 0:
        raise ValueError("max_quote_age_seconds must be a non-negative integer.")
    spread_limit = _decimal(max_spread_fraction, "max_spread_fraction")
    if spread_limit < 0 or spread_limit > Decimal("0.10"):
        raise ValueError("max_spread_fraction must be between 0 and 10%.")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime.")
    # NFO contract expiry is defined by the Indian exchange calendar.
    # Compare against IST rather than UTC to avoid accepting an expired
    # contract during the UTC/IST date-boundary window.
    from zoneinfo import ZoneInfo
    exchange_today = now.astimezone(ZoneInfo("Asia/Kolkata")).date()
    if instrument.expiry < exchange_today:
        raise ValueError("Expired derivative contracts cannot be traded.")
    if strategy_version is not None:
        strategy_version = str(strategy_version).strip()
        if not strategy_version or len(strategy_version) > 100:
            raise ValueError("strategy_version must contain 1 to 100 characters.")

    if proposal_id is not None and (
        not isinstance(proposal_id, str)
        or len(proposal_id) != 64
        or any(ch not in "0123456789abcdef" for ch in proposal_id)
    ):
        raise ValueError("proposal_id must be a lowercase SHA-256 ID.")

    fill = _validated_fill(
        instrument, side, quote, now, max_quote_age_seconds, spread_limit
    )
    fill_paise = _paise(fill)
    gross_paise = fill_paise * quantity
    fee_paise = int(
        (Decimal(gross_paise) * fee_fraction).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )

    safety = get_derivative_kill_switch(db_path)
    if side == "BUY" and safety["entries_halted"]:
        raise ValueError("Derivative paper entries are halted: " + str(safety["reason"]))

    margin_per_lot_paise = 0
    if instrument.kind == "FUTURE" and side == "BUY":
        if futures_margin_per_lot is None:
            raise ValueError("Futures BUY requires an explicit estimated margin per lot.")
        margin_per_lot_paise = _money_paise(futures_margin_per_lot, "futures_margin_per_lot")
        if margin_per_lot_paise <= 0:
            raise ValueError("Estimated futures margin per lot must be positive.")
    elif futures_margin_per_lot is not None:
        margin_per_lot_paise = _money_paise(futures_margin_per_lot, "futures_margin_per_lot")

    stop = instrument.validate_price(stop_price) if stop_price is not None else None
    target = instrument.validate_price(target_price) if target_price is not None else None
    if side == "BUY":
        if target is not None and instrument.kind != "OPTION":
            raise ValueError("Target prices are currently supported for long options only.")
        if target is not None and target <= fill:
            raise ValueError("Long-option target must be above the simulated entry fill.")
        if stop is None:
            raise ValueError("A protective stop price is mandatory for derivative paper entries.")
        if stop >= fill:
            raise ValueError("Protective stop must be below the simulated long entry fill.")
        if target is not None and target <= stop:
            raise ValueError("Long-option target must be above the protective stop.")

    with _connect(db_path) as connection:
        columns = {row["name"] for row in connection.execute(
            "PRAGMA table_info(paper_derivative_positions)"
        ).fetchall()}
        if "target_price_paise" not in columns:
            connection.execute(
                "ALTER TABLE paper_derivative_positions ADD COLUMN target_price_paise INTEGER"
            )
        connection.execute("BEGIN IMMEDIATE")
        if proposal_id is not None:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS paper_derivative_proposal_executions (
                    proposal_id TEXT PRIMARY KEY,
                    order_id INTEGER NOT NULL UNIQUE,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (order_id) REFERENCES paper_derivative_orders(id)
                )
            """)
            prior = connection.execute("""
                SELECT o.*, t.realized_pnl_paise
                FROM paper_derivative_proposal_executions p
                JOIN paper_derivative_orders o ON o.id=p.order_id
                JOIN paper_derivative_trades t ON t.order_id=o.id
                WHERE p.proposal_id=?
            """, (proposal_id,)).fetchone()
            if prior is not None:
                return {
                    "order_id": prior["id"],
                    "contract_key": prior["contract_key"],
                    "side": prior["side"],
                    "lots": prior["lots"],
                    "quantity": prior["quantity"],
                    "fill_price": prior["price_paise"] / 100,
                    "fees": prior["fees_paise"] / 100,
                    "realized_pnl": prior["realized_pnl_paise"] / 100,
                    "status": prior["status"],
                    "fill_source": "ASK" if prior["side"] == "BUY" else "BID",
                    "margin_model": "RECOVERED_PRIOR_PAPER_FILL",
                    "duplicate": True,
                }
        # Re-read the portfolio-wide entry halt while holding the same
        # write transaction used for the fill. The earlier check is a fast
        # rejection only; this closes the race with a concurrent risk worker
        # enabling the kill switch between validation and BEGIN IMMEDIATE.
        if side == "BUY":
            locked_safety = connection.execute(
                "SELECT entries_halted, reason "
                "FROM paper_safety_controls WHERE id=1"
            ).fetchone()
            if locked_safety is None or bool(locked_safety["entries_halted"]):
                reason = locked_safety["reason"] if locked_safety is not None else "safety state unavailable"
                raise ValueError(
                    "Derivative paper entries are halted: " + str(reason)
                )

        account = connection.execute(
            "SELECT * FROM paper_account WHERE id=1"
        ).fetchone()
        if account is None:
            raise RuntimeError("Shared Paper account is not initialized.")
        position = connection.execute(
            "SELECT * FROM paper_derivative_positions WHERE contract_key=?",
            (instrument.contract_key,),
        ).fetchone()
        cash = int(account["available_cash_paise"])
        reserved_cash_paise = active_reserved_paise(connection, exclude_proposal_id=proposal_id)
        spendable_cash = max(0, cash - reserved_cash_paise)
        reserved = int(account["reserved_margin_paise"])
        realized = 0
        new_cash = cash
        new_reserved = reserved

        if position is not None and not int(position["execution_managed"]):
            raise ValueError("Snapshot-only derivative positions cannot be traded; open through paper execution.")

        if side == "BUY":
            open_count = connection.execute(
                "SELECT COUNT(*) AS n FROM paper_derivative_positions"
            ).fetchone()["n"]
            # The account is shared with NSE cash. Enforce the same portfolio
            # position ceiling across both segments while holding this ledger's
            # BEGIN IMMEDIATE transaction.
            cash_open_count = connection.execute(
                "SELECT COUNT(*) AS n FROM paper_positions"
            ).fetchone()["n"]
            open_count += int(cash_open_count)
            # Keep F&O within the central cash risk engine's three-position
            # portfolio ceiling; a looser derivative-only limit would violate
            # the shared account policy.
            from risk_manager.engine import MAX_CONCURRENT_POSITIONS
            portfolio_position_limit = min(
                int(safety["max_open_positions"]),
                MAX_CONCURRENT_POSITIONS,
            )
            is_new_position = position is None
            if is_new_position and open_count >= portfolio_position_limit:
                raise ValueError("Maximum concurrent derivative positions reached.")
            if position is not None and position["holding_style"] != instrument.holding_style:
                raise ValueError("Close the existing position before changing holding style.")
            if position is not None and position["strategy_version"] not in (None, strategy_version):
                raise ValueError("Close the existing contract position before changing strategy version.")
            old_lots = int(position["lots"]) if position else 0
            old_qty = int(position["quantity"]) if position else 0
            old_cost = int(position["average_price_paise"]) * old_qty if position else 0
            if instrument.kind == "OPTION":
                debit = gross_paise + fee_paise
                if debit > spendable_cash:
                    raise ValueError("Insufficient shared Paper cash for option premium and fees.")
                new_cash -= debit
                new_avg = int(Decimal(old_cost + debit) / Decimal(old_qty + quantity))
                new_margin = int(position["margin_reserved_paise"]) if position else 0
            else:
                margin = margin_per_lot_paise * lots
                if margin + fee_paise > spendable_cash:
                    raise ValueError("Insufficient shared Paper cash for estimated futures margin.")
                new_cash -= margin + fee_paise
                new_reserved += margin
                new_margin = (int(position["margin_reserved_paise"]) if position else 0) + margin
                # Entry fees are included in cost per unit for net realized P&L.
                new_avg = int(Decimal(old_cost + gross_paise + fee_paise) / Decimal(old_qty + quantity))
            stop_risk_paise = (fill_paise - _paise(stop)) * (old_qty + quantity)
            capital_paise = int(account["initial_capital_paise"])
            max_risk_paise = int(Decimal(capital_paise) * Decimal(str(safety["max_risk_fraction"])))
            if stop_risk_paise <= 0 or stop_risk_paise > max_risk_paise:
                raise ValueError("Derivative position stop risk exceeds the configured per-position risk limit.")
            new_lots = old_lots + lots
            new_qty = old_qty + quantity
            connection.execute("""
                INSERT INTO paper_derivative_positions (
                    contract_key, symbol, exchange, instrument_kind, strategy, holding_style,
                    underlying, expiry, strike, option_right, lot_size, lots,
                    quantity, average_price_paise, stop_price_paise, target_price_paise,
                    margin_reserved_paise, strategy_version, execution_managed
                ) VALUES (?, ?, 'NFO', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(contract_key) DO UPDATE SET
                    lots=excluded.lots, quantity=excluded.quantity,
                    average_price_paise=excluded.average_price_paise,
                    margin_reserved_paise=excluded.margin_reserved_paise,
                    strategy_version=excluded.strategy_version,
                    holding_style=excluded.holding_style,
                    stop_price_paise=excluded.stop_price_paise,
                    target_price_paise=excluded.target_price_paise,
                    execution_managed=1,
                    updated_at=CURRENT_TIMESTAMP
            """, (
                instrument.contract_key, instrument.symbol, instrument.kind,
                instrument.strategy, instrument.holding_style, str(instrument.underlying).upper(),
                instrument.expiry.isoformat(),
                str(instrument.strike) if instrument.strike is not None else None,
                instrument.option_right, instrument.lot_size, new_lots, new_qty,
                new_avg, _paise(stop), _paise(target) if target is not None else None, new_margin, strategy_version,
            ))
        else:
            if position is None:
                raise ValueError("No open long derivative position exists for this contract.")
            old_lots = int(position["lots"])
            if lots > old_lots:
                raise ValueError("Cannot sell more lots than the open long position.")
            old_qty = int(position["quantity"])
            remaining_lots = old_lots - lots
            remaining_qty = remaining_lots * instrument.lot_size
            avg = int(position["average_price_paise"])
            entry_cost_closed = avg * quantity
            if instrument.kind == "OPTION":
                proceeds = gross_paise - fee_paise
                new_cash += proceeds
                realized = proceeds - entry_cost_closed
                new_margin = int(position["margin_reserved_paise"])
            else:
                released_margin = (
                    int(position["margin_reserved_paise"]) * lots // old_lots
                )
                variation = (fill_paise * quantity) - entry_cost_closed
                realized = variation - fee_paise
                new_cash += released_margin + realized
                new_reserved -= released_margin
                new_margin = int(position["margin_reserved_paise"]) - released_margin
            if remaining_lots == 0:
                connection.execute(
                    "DELETE FROM paper_derivative_positions WHERE contract_key=?",
                    (instrument.contract_key,),
                )
            else:
                connection.execute("""
                    UPDATE paper_derivative_positions
                    SET lots=?, quantity=?, margin_reserved_paise=?,
                        updated_at=CURRENT_TIMESTAMP
                    WHERE contract_key=?
                """, (remaining_lots, remaining_qty, new_margin, instrument.contract_key))
            if new_cash < 0 or new_reserved < 0:
                raise RuntimeError("Derivative account accounting invariant failed.")

        order = connection.execute("""
            INSERT INTO paper_derivative_orders (
                contract_key, symbol, side, lots, quantity, price_paise,
                fees_paise, status, strategy, strategy_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'FILLED', ?, ?)
        """, (
            instrument.contract_key, instrument.symbol, side, lots,
            quantity, fill_paise, fee_paise, instrument.strategy, strategy_version,
        ))
        order_id = order.lastrowid
        if proposal_id is not None:
            connection.execute(
                "INSERT INTO paper_derivative_proposal_executions(proposal_id,order_id) VALUES(?,?)",
                (proposal_id, order_id),
            )
        connection.execute("""
            INSERT INTO paper_derivative_trades (
                order_id, contract_key, symbol, side, lots, quantity,
                price_paise, fees_paise, realized_pnl_paise, strategy,
                strategy_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order_id, instrument.contract_key, instrument.symbol, side,
            lots, quantity, fill_paise, fee_paise, realized,
            instrument.strategy, strategy_version,
        ))
        if proposal_id is not None and side == "BUY":
            connection.execute(
                "UPDATE paper_capital_reservations SET status='CONSUMED',updated_at=CURRENT_TIMESTAMP WHERE proposal_id=? AND status='ACTIVE'",
                (proposal_id,),
            )
        connection.execute("""
            UPDATE paper_account
            SET available_cash_paise=?, reserved_margin_paise=?,
                realized_pnl_paise=realized_pnl_paise+?,
                updated_at=CURRENT_TIMESTAMP
            WHERE id=1
        """, (new_cash, new_reserved, realized))

    return {
        "order_id": order_id, "contract_key": instrument.contract_key,
        "side": side, "lots": lots, "quantity": quantity,
        "fill_price": fill_paise / 100, "fees": fee_paise / 100,
        "realized_pnl": realized / 100,
        "status": "FILLED", "fill_source": "ASK" if side == "BUY" else "BID",
        "margin_model": "ESTIMATED_PER_LOT" if instrument.kind == "FUTURE" else "PREMIUM_PAID",
    }


def get_derivative_proposal_execution(proposal_id, db_path=DEFAULT_DB_PATH):
    """Return the committed derivative Paper fill linked to a proposal ID."""
    if (
        not isinstance(proposal_id, str)
        or len(proposal_id) != 64
        or any(ch not in "0123456789abcdef" for ch in proposal_id)
    ):
        raise ValueError("proposal_id must be a lowercase SHA-256 ID.")
    with _connect(db_path) as connection:
        table = connection.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='paper_derivative_proposal_executions'
        """).fetchone()
        if table is None:
            return None
        row = connection.execute("""
            SELECT o.*, t.realized_pnl_paise
            FROM paper_derivative_proposal_executions p
            JOIN paper_derivative_orders o ON o.id=p.order_id
            JOIN paper_derivative_trades t ON t.order_id=o.id
            WHERE p.proposal_id=?
        """, (proposal_id,)).fetchone()
    if row is None:
        return None
    return {
        "order_id": row["id"],
        "contract_key": row["contract_key"],
        "side": row["side"],
        "lots": row["lots"],
        "quantity": row["quantity"],
        "fill_price": row["price_paise"] / 100,
        "fees": row["fees_paise"] / 100,
        "realized_pnl": row["realized_pnl_paise"] / 100,
        "status": row["status"],
        "fill_source": "ASK" if row["side"] == "BUY" else "BID",
        "margin_model": "RECOVERED_PRIOR_PAPER_FILL",
        "duplicate": True,
    }
