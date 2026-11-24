"""Local-only Zerodha Kite Connect login callback for WealthPilot.

Run with: python -m brokers.zerodha.auth_server
The browser opens only when the saved session is missing or no longer valid.
"""
from threading import Timer
import webbrowser

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse, HTMLResponse
from kiteconnect import KiteConnect

from brokers.zerodha.config import API_KEY, API_SECRET, validate_credentials
from brokers.zerodha.session_store import save_session, clear_session

HOST = "127.0.0.1"
PORT = 8000
LOGIN_URL = f"http://{HOST}:{PORT}/auth/login"

app = FastAPI(
    title="WealthPilot Zerodha Authentication",
    docs_url=None,
    redoc_url=None,
)


@app.get("/health")
def health():
    return {"service": "WealthPilot Zerodha auth", "status": "running"}


@app.get("/auth/status")
def auth_status():
    """Validate the saved token against Kite; never return the token itself."""
    try:
        from brokers.zerodha.client import validate_session
        profile = validate_session()
    except Exception as exc:
        return {
            "authenticated": False,
            "reason": type(exc).__name__,
            "login_url": LOGIN_URL,
        }
    return {
        "authenticated": True,
        "user_id": profile.get("user_id"),
        "user_name": profile.get("user_name"),
        "broker": profile.get("broker"),
    }


@app.get("/auth/login")
def login():
    try:
        validate_credentials()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return RedirectResponse(KiteConnect(api_key=API_KEY).login_url())


@app.get("/auth/callback", response_class=HTMLResponse)
def callback(request_token: str = Query(...), status: str | None = None):
    if status == "error":
        raise HTTPException(status_code=400, detail="Zerodha login was not completed.")
    try:
        validate_credentials()
        kite = KiteConnect(api_key=API_KEY)
        session = kite.generate_session(request_token, api_secret=API_SECRET)
        save_session(session)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Authentication failed ({type(exc).__name__}). Please retry login.",
        ) from exc
    return HTMLResponse(
        "<h2>WealthPilot connected to Zerodha successfully.</h2>"
        "<p>Your daily access token was saved locally in the ignored .secrets folder.</p>"
        "<p>You can close this tab. WealthPilot can now validate the session.</p>"
    )


@app.post("/auth/logout")
def logout():
    clear_session()
    return {"status": "local_session_cleared"}


def main():
    """Start a loopback-only auth server and prompt login only when needed."""
    try:
        from brokers.zerodha.client import validate_session
        validate_session()
        needs_login = False
        print("WealthPilot: saved Zerodha Kite session is valid.")
    except Exception:
        needs_login = True
        print("WealthPilot: Zerodha login required; opening the official Kite login.")

    if needs_login:
        # Delay browser launch until the local callback server has had time to bind.
        Timer(1.0, webbrowser.open, args=(LOGIN_URL,)).start()

    # Never expose the local authentication callback on the LAN.
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
