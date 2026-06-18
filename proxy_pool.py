"""Load and assign proxies from proxy.txt (host:port:user:pass per line)."""
import itertools
import logging
import threading
from pathlib import Path

import requests

from config import PROXY_FILE, USE_PROXIES

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_worker_ids = itertools.count()
_proxies: list[dict[str, str]] | None = None


def _parse_line(line: str) -> dict[str, str] | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    parts = line.split(":")
    if len(parts) != 4:
        logger.warning("Skipping invalid proxy line: %s", line)
        return None
    host, port, user, password = parts
    url = f"http://{user}:{password}@{host}:{port}"
    return {"http": url, "https": url}


def _proxy_label(proxy: dict[str, str]) -> str:
    url = proxy.get("http", "")
    return url.split("@")[-1] if "@" in url else url


def load_proxies(path: str | Path | None = None) -> list[dict[str, str]]:
    path = Path(path or PROXY_FILE)
    if not path.is_file():
        return []
    proxies = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            proxy = _parse_line(line)
            if proxy:
                proxies.append(proxy)
    return proxies


def get_proxies() -> list[dict[str, str]]:
    global _proxies
    if _proxies is None:
        _proxies = load_proxies() if USE_PROXIES else []
        if USE_PROXIES and not _proxies:
            logger.warning("REDFIN_USE_PROXIES=true but no proxies loaded from %s", PROXY_FILE)
        elif _proxies:
            logger.info("Loaded %s proxies from %s", len(_proxies), PROXY_FILE)
    return _proxies


def proxy_for_worker(worker_id: int | None = None) -> dict[str, str] | None:
    proxies = get_proxies()
    if not proxies:
        return None
    if worker_id is None:
        with _lock:
            worker_id = next(_worker_ids)
    return proxies[worker_id % len(proxies)]


def apply_proxy(session: requests.Session, worker_id: int | None = None) -> str | None:
    """Attach proxy to session. Returns host:port label for logging."""
    proxy = proxy_for_worker(worker_id)
    if not proxy:
        return None
    session.proxies.update(proxy)
    return _proxy_label(proxy)


def create_session(worker_id: int | None = None) -> requests.Session:
    session = requests.Session()
    label = apply_proxy(session, worker_id)
    if label:
        logger.debug("Session assigned proxy %s", label)
    return session


def warn_if_workers_exceed_proxies(workers: int) -> None:
    proxies = get_proxies()
    if proxies and workers > len(proxies):
        logger.warning(
            "REDFIN_WORKERS=%s exceeds proxy count=%s — some workers will share proxies",
            workers,
            len(proxies),
        )
