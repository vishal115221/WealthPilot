from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse, HTMLResponse
from kiteconnect import KiteConnect
from brokers.zerodha.config import API_KEY, API_SECRET, validate_credentials
from brokers.zerodha.session_store import save_session, clear_session

app = FastAPI(title="WealthPilot Zerodha Authentication", docs_url=None, redoc_url=None)

@app.get("/health")
def health():
    return {"service": "WealthPilot Zerodha auth", "status": "running"}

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
            detail=f"Authentication failed ({type(exc).__name__}). Please retry login."
        ) from exc
    return HTMLResponse(
        "<h2>WealthPilot connected to Zerodha successfully.</h2>"
        "<p>Your daily access token was saved locally in the ignored .secrets folder.</p>"
        "<p>You can close this tab.</p>"
    )

@app.post("/auth/logout")
def logout():
    clear_session()
    return {"status": "local_session_cleared"}
