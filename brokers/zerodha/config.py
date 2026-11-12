import os
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("ZERODHA_API_KEY", "").strip()
API_SECRET = os.getenv("ZERODHA_API_SECRET", "").strip()

def validate_credentials():
    missing = [name for name, value in (
        ("ZERODHA_API_KEY", API_KEY),
        ("ZERODHA_API_SECRET", API_SECRET),
    ) if not value]
    if missing:
        raise RuntimeError("Missing settings in .env: " + ", ".join(missing))
