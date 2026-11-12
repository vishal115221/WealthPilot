# WealthPilot Zerodha authentication

This module performs local Kite Connect login, handles the callback, stores the
daily access token locally, and validates the session using a read-only profile
request. It does not place orders.

## .env
Keep real values only in the root `.env`:
```env
ZERODHA_API_KEY=your_actual_api_key
ZERODHA_API_SECRET=your_actual_api_secret
```
The redirect URL in the Zerodha developer console must exactly be:
`http://127.0.0.1:8000/auth/callback`

## .gitignore
Ensure these entries exist (do not delete existing entries):
```gitignore
.env
.secrets/
```

## Run
With `.venv` activated, from the project root:
```powershell
python -m uvicorn brokers.zerodha.auth_server:app --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000/auth/login`, complete Zerodha login and 2FA.

In a second terminal:
```powershell
python -c "from brokers.zerodha.client import validate_session; print(validate_session())"
```
This is a read-only profile check; it does not place orders.

Access tokens are sensitive and expire daily. Repeat login each trading day.
Never share `.env`, `.secrets/zerodha_session.json`, API secrets or access tokens.
Keep the server bound to 127.0.0.1; do not expose it publicly.

The free Personal API does not include Kite Connect live WebSocket market data
or historical candle data; those require the applicable paid plan.
