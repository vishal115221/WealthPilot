import json
import os
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
SESSION_DIR = ROOT / ".secrets"
SESSION_FILE = SESSION_DIR / "zerodha_session.json"

def save_session(session):
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "access_token": session["access_token"],
        "user_id": session.get("user_id"),
        "user_name": session.get("user_name"),
        "saved_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    SESSION_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(SESSION_FILE, 0o600)
    except OSError:
        pass

def load_session():
    if not SESSION_FILE.exists():
        return None
    try:
        return json.loads(SESSION_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

def clear_session():
    if SESSION_FILE.exists():
        SESSION_FILE.unlink()
