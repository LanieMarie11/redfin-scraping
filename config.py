"""Load configuration from .env (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent
load_dotenv(_ROOT / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int | None = None) -> int | None:
    val = os.getenv(name)
    if val is None or val.strip() == "":
        return default
    return int(val)


# Paths
STATE_DATA_DIR = os.getenv("STATE_DATA_DIR", "state_data")
REDFIN_JSON = os.path.join(STATE_DATA_DIR, "0_Redfin.json")
LOG_FILE = os.getenv("LOG_FILE", "redfin_data.log")

# Database
NEON_DATABASE_URL = os.getenv("NEON_DATABASE_URL", "")

# Stage 2 — property details
SAVE_TO_NEON = _env_bool("SAVE_TO_NEON", True)
WORKERS = _env_int("REDFIN_WORKERS", 5) or 5
REDFIN_DETAIL_LIMIT = _env_int("REDFIN_DETAIL_LIMIT")
DETAIL_MAX_CONCURRENT = _env_int("REDFIN_DETAIL_MAX_CONCURRENT", 5) or 5
DETAIL_REQUEST_DELAY = float(os.getenv("REDFIN_DETAIL_DELAY", "0.2"))
REQUEST_TIMEOUT = _env_int("REDFIN_REQUEST_TIMEOUT", 30) or 30
REQUEST_RETRIES = _env_int("REDFIN_REQUEST_RETRIES", 3) or 3
REQUEST_RETRY_BACKOFF = float(os.getenv("REDFIN_REQUEST_RETRY_BACKOFF", "2"))

# Stage 1 — property list
PAGE_SIZE = _env_int("REDFIN_PAGE_SIZE", 10000) or 10000
STATE_FETCH_DELAY = float(os.getenv("REDFIN_STATE_DELAY", "1"))

# HTTP
REDFIN_USER_AGENT = os.getenv(
    "REDFIN_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
)
REDFIN_COOKIE = os.getenv("REDFIN_COOKIE", "")

# Proxies (proxy.txt: host:port:user:pass per line)
PROXY_FILE = os.getenv("REDFIN_PROXY_FILE", "proxy.txt")
USE_PROXIES = _env_bool("REDFIN_USE_PROXIES", True)


def get_headers() -> dict:
    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "referer": "https://www.redfin.com/",
        "sec-ch-ua": '"Chromium";v="144", "Google Chrome";v="144", "Not-A.Brand";v="99"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "user-agent": REDFIN_USER_AGENT,
    }
    if REDFIN_COOKIE:
        headers["cookie"] = REDFIN_COOKIE
    return headers
