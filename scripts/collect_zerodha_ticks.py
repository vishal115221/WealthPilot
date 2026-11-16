"""Collect read-only Zerodha live ticks into the local SQLite database."""
from __future__ import annotations

import argparse
import logging

from brokers.zerodha.market_stream import create_market_stream
from data.live_market_store import (
    DEFAULT_DB_PATH,
    initialize_live_market_store,
    save_live_ticks,
    update_stream_status,
)
from data.providers.zerodha_provider import ZerodhaMarketDataProvider


def collect_ticks(symbols, *, exchange="NSE", db_path=DEFAULT_DB_PATH):
    initialize_live_market_store(db_path)
    provider = ZerodhaMarketDataProvider()
    instruments = provider.get_instruments(exchange)
    requested = {str(symbol).strip().upper() for symbol in symbols}
    selected = instruments.loc[
        instruments["tradingsymbol"].astype(str).str.upper().isin(requested)
    ]
    found = set(selected["tradingsymbol"].astype(str).str.upper())
    missing = sorted(requested - found)
    if missing:
        raise LookupError("Instrument(s) not found: " + ", ".join(missing))
    tokens = sorted(set(int(value) for value in selected["instrument_token"]))
    token_names = {
        int(row.instrument_token): str(row.tradingsymbol)
        for row in selected.itertuples()
    }

    def on_ticks(ticks):
        count = save_live_ticks(ticks, db_path)
        for tick in ticks:
            token = tick.get("instrument_token")
            logging.info(
                "%s price=%s volume_traded=%s tick_saved=%s",
                token_names.get(token, token),
                tick.get("last_price"),
                tick.get("volume_traded"),
                count,
            )

    def on_connect(response):
        logging.info("Connected to Zerodha market stream: %s", response)
        update_stream_status("RUNNING", clear_error=True, db_path=db_path)

    def on_close(code, reason):
        logging.warning("Market stream closed: %s %s", code, reason)
        update_stream_status("DISCONNECTED", error=f"{code}: {reason}", db_path=db_path)

    def on_error(code, reason):
        logging.error("Market stream error: %s %s", code, reason)
        update_stream_status("ERROR", error=f"{code}: {reason}", db_path=db_path)

    def on_reconnect(attempt, delay):
        logging.warning(
            "Zerodha reconnect attempt %s; next retry delay=%s seconds",
            attempt,
            delay,
        )
        update_stream_status(
            "RECONNECTING",
            error=f"Reconnect attempt {attempt}; retry delay {delay}s",
            db_path=db_path,
        )

    def on_noreconnect():
        message = "Zerodha automatic reconnect exhausted all retry attempts."
        logging.error(message)
        update_stream_status("ERROR", error=message, db_path=db_path)

    ticker = create_market_stream(
        tokens,
        on_ticks=on_ticks,
        on_connect=on_connect,
        on_close=on_close,
        on_error=on_error,
        on_reconnect=on_reconnect,
        on_noreconnect=on_noreconnect,
    )
    # Configure the KiteTicker reconnect loop using its supported method.
    ticker.enable_reconnect(reconnect=True, interval=5, retries=50)

    update_stream_status("CONNECTING", clear_error=True, db_path=db_path)
    logging.info(
        "Collecting ticks for %s (automatic reconnect enabled; max 50 attempts). "
        "Press Ctrl+C to stop.",
        ", ".join(sorted(requested)),
    )
    try:
        ticker.connect()
    except KeyboardInterrupt:
        logging.info("Collector stopped by user.")
    except Exception as exc:
        logging.exception("Collector terminated unexpectedly.")
        update_stream_status("ERROR", error=str(exc), db_path=db_path)
        raise
    finally:
        # Preserve the last disconnect/error reason for post-run diagnostics.
        update_stream_status("STOPPED", db_path=db_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="RELIANCE,TCS,INFY,HDFCBANK,ICICIBANK")
    parser.add_argument("--exchange", default="NSE")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    collect_ticks(
        [item.strip() for item in args.symbols.split(",") if item.strip()],
        exchange=args.exchange,
        db_path=args.db,
    )


if __name__ == "__main__":
    main()
