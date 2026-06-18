"""Shared Redfin API helpers."""
import json
import logging
import time

import requests

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {403, 429, 500, 502, 503, 504}
_RATE_LIMIT_STATUSES = {403, 429}


def request_with_retry(
    session,
    method,
    url,
    *,
    max_retries=3,
    backoff=2.0,
    timeout=30,
    benign_statuses=None,
    **kwargs,
):
    """HTTP request with retries on transient errors and 429/5xx responses.

    Status codes in *benign_statuses* are returned as-is (no retry, no raise).
    Use for expected client errors such as 400 when a resource does not exist.
    """
    benign = frozenset(benign_statuses or ())
    last_exc = None
    for attempt in range(1, max_retries + 1):
        try:
            response = session.request(method, url, timeout=timeout, **kwargs)
            if response.status_code in benign:
                return response
            if response.status_code in _RETRYABLE_STATUS:
                if attempt < max_retries:
                    multiplier = 3 if response.status_code in _RATE_LIMIT_STATUSES else 1
                    wait = backoff * attempt * multiplier
                    logger.warning(
                        "HTTP %s for %s (attempt %s/%s), retrying in %ss",
                        response.status_code,
                        url,
                        attempt,
                        max_retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue
                response.raise_for_status()
            response.raise_for_status()
            return response
        except (requests.RequestException, OSError) as exc:
            last_exc = exc
            if attempt < max_retries:
                wait = backoff * attempt
                logger.warning(
                    "Request failed for %s (attempt %s/%s): %s — retrying in %ss",
                    url,
                    attempt,
                    max_retries,
                    exc,
                    wait,
                )
                time.sleep(wait)
                continue
            raise
    if last_exc:
        raise last_exc
    raise RuntimeError(f"Request failed for {url}")


def normalize_listing_url(url):
    """Canonical https URL used for DB uniqueness."""
    if not url:
        return None
    url = url.strip()
    if url.startswith("http"):
        return url
    if url.startswith("/"):
        return "https://www.redfin.com" + url
    return "https://www.redfin.com/" + url.lstrip("/")


def parse_redfin_response(text):
    if not text:
        return None
    text = text.strip()
    for prefix in (")]}'", ")]}\n", "&&&", "{}&&"):
        if text.startswith(prefix):
            text = text[len(prefix) :].lstrip()
            break
    if text.startswith("'") and text.endswith("'"):
        text = text[1:-1]
    decoder = json.JSONDecoder()
    start = 0
    while start < len(text):
        start = text.find("{", start)
        if start == -1:
            return None
        try:
            data, _ = decoder.raw_decode(text[start:])
            if isinstance(data, dict) and data:
                return data
        except json.JSONDecodeError:
            pass
        start += 1
    return None
