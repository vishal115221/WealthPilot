
"""Simulated execution engine for WealthPilot paper trading.

Version 1 supports Indian cash equity with whole-share quantities.
No broker API is imported or called.

An optional existing SQLite connection allows callers to combine
risk validation and paper execution inside one transaction.
"""

from contextlib import nullcontext
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from paper_trading.ledger import DEFAULT_DB_PATH, _connect, _to_paise
from config.capabilities import require_capability


def _decimal(value, field_name):
    """Convert a value to a finite Decimal."""
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"{field_name} must be a valid number.")

    if not result.is_finite():
        raise ValueError(f"{field_name} must be finite.")

    return result


def _validate_order(symbol, exchange, side, quantity, price, fee_rate):
    symbol = str(symbol).strip().upper()
    exchange = str(exchange).strip().upper()
    side = str(side).strip().upper()

    if not symbol:
        raise ValueError("Symbol cannot be blank.")

    if not exchange:
        raise ValueError("Exchange cannot be blank.")

    if side not in {"BUY", "SELL"}:
        raise ValueError("Side must be BUY or SELL.")

    quantity = _decimal(quantity, "Quantity")

    if quantity <= 0:
        raise ValueError("Quantity must be positive.")

    if quantity != quantity.to_integral_value():
        raise ValueError(
            "Indian cash equity supports whole-share quantities only."
        )

    price_paise = _to_paise(price)

    if price_paise <= 0:
        raise ValueError("Price must be positive.")

    fee_rate = _decimal(fee_rate, "Fee rate")

    if fee_rate < 0 or fee_rate >= 1:
        raise ValueError("Fee rate must be between 0 and 1.")

    return symbol, exchange, side, int(quantity), price_paise, fee_rate


def _execute_paper_order(
    symbol,
    exchange,
    side,
    quantity,
    price,
    fee_rate=0.001,
    db_path=DEFAULT_DB_PATH,
    connection=None,
    stop_price=None,
    strategy="UNATTRIBUTED",
    capability_db_path=None,
    idempotency_key=None,
):
    """Internal ledger primitive; application code must use safe execution.

    If connection is supplied, the caller owns the transaction.
    Otherwise, this function opens and manages its own transaction.
    """

    (
        symbol,
        exchange,
        side,
        quantity,
        price_paise,
        fee_rate,
    ) = _validate_order(
        symbol,
        exchange,
        side,
        quantity,
        price,
        fee_rate,
    )

    capability_kwargs = {} if capability_db_path is None else {"db_path": capability_db_path}
    strategy = str(strategy).strip().upper()
    if strategy not in {"INTRADAY", "SWING", "UNATTRIBUTED"}:
        raise ValueError("Strategy must be INTRADAY, SWING or UNATTRIBUTED.")
    # Disabling Paper blocks new exposure, but must never prevent a risk-reducing
    # SELL that closes or reduces an existing position.
    if side == "BUY":
        require_capability("trading.paper", **capability_kwargs)
        require_capability("segment.nse_cash", **capability_kwargs)
        if strategy == "INTRADAY":
            require_capability("strategy.intraday", **capability_kwargs)
        elif strategy == "SWING":
            require_capability("strategy.swing", **capability_kwargs)

    stop_price_paise = None
    if stop_price is not None:
        stop_price_paise = _to_paise(stop_price)
        if stop_price_paise <= 0 or stop_price_paise >= price_paise:
            raise ValueError("Stop price must be positive and below execution price.")

    quantity_decimal = Decimal(quantity)
    gross_paise = price_paise * quantity

    fee_paise = int(
        (Decimal(gross_paise) * fee_rate).quantize(
            Decimal("1"),
            rounding=ROUND_HALF_UP,
        )
    )

    owns_connection = connection is None

    connection_context = (
        _connect(db_path)
        if owns_connection
        else nullcontext(connection)
    )

    with connection_context as connection:
        if owns_connection:
            connection.execute("BEGIN IMMEDIATE")

        table_exists = connection.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name = 'paper_account'
        """).fetchone()

        if table_exists is None:
            raise RuntimeError(
                "Paper account is not initialized. "
                "Call initialize_ledger() first."
            )

        if idempotency_key is not None:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS paper_proposal_executions (
                    proposal_id TEXT PRIMARY KEY,
                    order_id INTEGER UNIQUE,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (order_id) REFERENCES paper_orders(id)
                )
            """)
            if (
                not isinstance(idempotency_key, str)
                or len(idempotency_key) != 64
                or any(ch not in "0123456789abcdef" for ch in idempotency_key)
            ):
                raise ValueError("idempotency_key must be a lowercase SHA-256 proposal ID.")
            marker = connection.execute(
                "SELECT order_id FROM paper_proposal_executions WHERE proposal_id=?",
                (idempotency_key,),
            ).fetchone()
            if marker is not None:
                if marker["order_id"] is None:
                    raise RuntimeError(
                        "A prior proposal execution is incomplete; manual ledger review is required."
                    )
                prior = connection.execute("""
                    SELECT o.*, t.fees_paise, t.realized_pnl_paise,
                           a.available_cash_paise
                    FROM paper_orders o
                    JOIN paper_trades t ON t.order_id=o.id
                    JOIN paper_account a ON a.id=1
                    WHERE o.id=?
                """, (marker["order_id"],)).fetchone()
                if prior is None:
                    raise RuntimeError(
                        "Proposal execution marker has no matching paper order; manual review required."
                    )
                return {
                    "order_id": prior["id"],
                    "symbol": prior["symbol"],
                    "exchange": prior["exchange"],
                    "side": prior["side"],
                    "quantity": prior["quantity"],
                    "execution_price": prior["price_paise"] / 100,
                    "gross_value": (prior["price_paise"] * prior["quantity"]) / 100,
                    "fees": prior["fees_paise"] / 100,
                    "realized_pnl": prior["realized_pnl_paise"] / 100,
                    "available_cash": prior["available_cash_paise"] / 100,
                    "strategy": prior["strategy"],
                    "status": prior["status"],
                    "duplicate": True,
                }
            connection.execute(
                "INSERT INTO paper_proposal_executions(proposal_id) VALUES (?)",
                (idempotency_key,),
            )

        account = connection.execute("""
            SELECT *
            FROM paper_account
            WHERE id = 1
        """).fetchone()

        if account is None:
            raise RuntimeError(
                "Paper account is not initialized. "
                "Call initialize_ledger() first."
            )

        position = connection.execute("""
            SELECT *
            FROM paper_positions
            WHERE symbol = ? AND exchange = ?
        """, (symbol, exchange)).fetchone()

        current_cash = account["available_cash_paise"]
        current_realized_pnl = account["realized_pnl_paise"]

        if position is not None and position["strategy"] != strategy:
            raise ValueError(
                "An open symbol position already belongs to strategy "
                f"{position['strategy']}; close it before changing strategy attribution."
            )

        if side == "BUY":
            total_debit = gross_paise + fee_paise

            if total_debit > current_cash:
                raise ValueError(
                    "Insufficient paper trading cash. "
                    f"Required: ₹{total_debit / 100:.2f}, "
                    f"Available: ₹{current_cash / 100:.2f}"
                )

            old_quantity = (
                Decimal(str(position["quantity"]))
                if position else Decimal("0")
            )

            old_average_price = (
                Decimal(position["average_price_paise"])
                if position else Decimal("0")
            )

            new_quantity = old_quantity + quantity_decimal

            total_cost = (
                old_quantity * old_average_price
                + Decimal(total_debit)
            )

            new_average_price = int(
                (total_cost / new_quantity).quantize(
                    Decimal("1"),
                    rounding=ROUND_HALF_UP,
                )
            )

            existing_stop = (
                position["stop_price_paise"]
                if position is not None and "stop_price_paise" in position.keys()
                else None
            )
            if stop_price_paise is None:
                selected_stop = existing_stop
            elif existing_stop is None:
                selected_stop = stop_price_paise
            else:
                selected_stop = max(existing_stop, stop_price_paise)
            if selected_stop is not None and selected_stop >= new_average_price:
                raise ValueError(
                    "The retained position stop must remain below the new average cost."
                )

            new_cash = current_cash - total_debit
            realized_pnl_change = 0

            connection.execute("""
                INSERT INTO paper_positions (
                    symbol,
                    exchange,
                    quantity,
                    average_price_paise,
                    stop_price_paise,
                    strategy
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, exchange) DO UPDATE SET
                    quantity = excluded.quantity,
                    average_price_paise = excluded.average_price_paise,
                    stop_price_paise = excluded.stop_price_paise,
                    strategy = excluded.strategy,
                    updated_at = CURRENT_TIMESTAMP
            """, (
                symbol,
                exchange,
                float(new_quantity),
                new_average_price,
                selected_stop,
                strategy,
            ))

        else:
            if position is None:
                raise ValueError(
                    f"No paper position exists for {symbol} on {exchange}."
                )

            held_quantity = Decimal(str(position["quantity"]))

            if quantity_decimal > held_quantity:
                raise ValueError(
                    "Insufficient holdings. "
                    f"Available: {held_quantity}, Requested: {quantity}"
                )

            average_price = Decimal(
                position["average_price_paise"]
            )

            net_proceeds = gross_paise - fee_paise

            cost_basis = int(
                (average_price * quantity_decimal).quantize(
                    Decimal("1"),
                    rounding=ROUND_HALF_UP,
                )
            )

            realized_pnl_change = net_proceeds - cost_basis
            new_cash = current_cash + net_proceeds

            remaining_quantity = held_quantity - quantity_decimal

            if remaining_quantity == 0:
                connection.execute("""
                    DELETE FROM paper_positions
                    WHERE symbol = ? AND exchange = ?
                """, (symbol, exchange))
            else:
                connection.execute("""
                    UPDATE paper_positions
                    SET quantity = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE symbol = ? AND exchange = ?
                """, (
                    float(remaining_quantity),
                    symbol,
                    exchange,
                ))

        cursor = connection.execute("""
            INSERT INTO paper_orders (
                symbol,
                exchange,
                side,
                order_type,
                quantity,
                price_paise,
                status,
                strategy
            )
            VALUES (?, ?, ?, 'MARKET', ?, ?, 'FILLED', ?)
        """, (
            symbol,
            exchange,
            side,
            quantity,
            price_paise,
            strategy,
        ))

        order_id = cursor.lastrowid

        if idempotency_key is not None:
            connection.execute(
                "UPDATE paper_proposal_executions SET order_id=? WHERE proposal_id=?",
                (order_id, idempotency_key),
            )

        connection.execute("""
            INSERT INTO paper_trades (
                order_id,
                symbol,
                exchange,
                side,
                quantity,
                price_paise,
                fees_paise,
                realized_pnl_paise,
                strategy
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order_id,
            symbol,
            exchange,
            side,
            quantity,
            price_paise,
            fee_paise,
            realized_pnl_change,
            strategy,
        ))

        new_realized_pnl = (
            current_realized_pnl + realized_pnl_change
        )

        connection.execute("""
            UPDATE paper_account
            SET available_cash_paise = ?,
                realized_pnl_paise = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        """, (
            new_cash,
            new_realized_pnl,
        ))

    return {
        "order_id": order_id,
        "symbol": symbol,
        "exchange": exchange,
        "side": side,
        "quantity": quantity,
        "execution_price": price_paise / 100,
        "gross_value": gross_paise / 100,
        "fees": fee_paise / 100,
        "realized_pnl": realized_pnl_change / 100,
        "available_cash": new_cash / 100,
        "strategy": strategy,
        "status": "FILLED",
    }


def get_paper_positions(db_path=DEFAULT_DB_PATH):
    """Return all open paper positions."""
    with _connect(db_path) as connection:
        rows = connection.execute("""
            SELECT *
            FROM paper_positions
            ORDER BY symbol, exchange
        """).fetchall()

    return [
        {
            "symbol": row["symbol"],
            "exchange": row["exchange"],
            "quantity": row["quantity"],
            "average_price": row["average_price_paise"] / 100,
            "stop_price": (
                row["stop_price_paise"] / 100
                if "stop_price_paise" in row.keys()
                and row["stop_price_paise"] is not None
                else None
            ),
            "strategy": row["strategy"] if "strategy" in row.keys() else "UNATTRIBUTED",
        }
        for row in rows
    ]


def get_paper_orders(db_path=DEFAULT_DB_PATH):
    """Return paper order history."""
    with _connect(db_path) as connection:
        rows = connection.execute("""
            SELECT *
            FROM paper_orders
            ORDER BY id DESC
        """).fetchall()

    return [dict(row) for row in rows]


def get_paper_trades(db_path=DEFAULT_DB_PATH):
    """Return paper execution history."""
    with _connect(db_path) as connection:
        rows = connection.execute("""
            SELECT *
            FROM paper_trades
            ORDER BY id DESC
        """).fetchall()

    return [dict(row) for row in rows]



def get_aggregate_open_risk(db_path=DEFAULT_DB_PATH):
    """Report planned stop risk across Paper positions; unknown stops stay explicit.

    This is an estimate, not a guaranteed loss cap (gaps/slippage can exceed stops).
    """
    with _connect(db_path) as connection:
        rows = connection.execute("""
            SELECT symbol, exchange, quantity, average_price_paise,
                   stop_price_paise
            FROM paper_positions
            ORDER BY symbol, exchange
        """).fetchall()

    total_risk_paise = 0
    unknown_positions = []
    position_risks = []
    for row in rows:
        if row["stop_price_paise"] is None:
            unknown_positions.append({
                "symbol": row["symbol"],
                "exchange": row["exchange"],
            })
            continue
        risk_paise = max(
            0,
            (row["average_price_paise"] - row["stop_price_paise"])
            * int(row["quantity"]),
        )
        total_risk_paise += risk_paise
        position_risks.append({
            "symbol": row["symbol"],
            "exchange": row["exchange"],
            "estimated_stop_risk": risk_paise / 100,
        })

    return {
        "estimated_total_open_risk": total_risk_paise / 100,
        "positions_with_known_stop": position_risks,
        "positions_with_unknown_stop": unknown_positions,
        "risk_complete": not unknown_positions,
        "warning": (
            "Planned stop risk is an estimate, not a guaranteed maximum loss."
        ),
    }

def get_paper_proposal_execution(proposal_id, db_path=DEFAULT_DB_PATH):
    """Return the already-committed paper order for a proposal, if any."""
    if (
        not isinstance(proposal_id, str)
        or len(proposal_id) != 64
        or any(ch not in "0123456789abcdef" for ch in proposal_id)
    ):
        raise ValueError("proposal_id must be a lowercase SHA-256 ID.")
    with _connect(db_path) as connection:
        table = connection.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='paper_proposal_executions'
        """).fetchone()
        if table is None:
            return None
        row = connection.execute("""
            SELECT o.*, t.fees_paise, t.realized_pnl_paise,
                   a.available_cash_paise
            FROM paper_proposal_executions p
            JOIN paper_orders o ON o.id=p.order_id
            JOIN paper_trades t ON t.order_id=o.id
            JOIN paper_account a ON a.id=1
            WHERE p.proposal_id=?
        """, (proposal_id,)).fetchone()
    if row is None:
        return None
    return {
        "order_id": row["id"],
        "symbol": row["symbol"],
        "exchange": row["exchange"],
        "side": row["side"],
        "quantity": row["quantity"],
        "execution_price": row["price_paise"] / 100,
        "gross_value": (row["price_paise"] * row["quantity"]) / 100,
        "fees": row["fees_paise"] / 100,
        "realized_pnl": row["realized_pnl_paise"] / 100,
        "available_cash": row["available_cash_paise"] / 100,
        "strategy": row["strategy"],
        "status": row["status"],
        "duplicate": True,
    }

