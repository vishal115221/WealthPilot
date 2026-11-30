from kiteconnect import KiteConnect
from brokers.zerodha.config import API_KEY, validate_credentials
from brokers.zerodha.session_store import load_session

# Bound broker HTTP requests so a stalled historical-candle response cannot
# leave scanner workers blocked indefinitely.
KITE_HTTP_TIMEOUT_SECONDS = 15


def get_authenticated_client():
    validate_credentials()
    session = load_session()
    if not session or not session.get("access_token"):
        raise RuntimeError("No saved session. Open http://127.0.0.1:8000/auth/login first.")
    kite = KiteConnect(api_key=API_KEY, timeout=KITE_HTTP_TIMEOUT_SECONDS)
    kite.set_access_token(session["access_token"])
    return kite


def validate_session():
    profile = get_authenticated_client().profile()
    return {
        "user_id": profile.get("user_id"),
        "user_name": profile.get("user_name"),
        "broker": profile.get("broker"),
        "exchanges": profile.get("exchanges", []),
    }
