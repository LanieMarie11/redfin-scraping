"""Discover US states from Redfin and write usa_states.json."""
import json
import logging
import time

from config import REQUEST_RETRIES, REQUEST_RETRY_BACKOFF, REQUEST_TIMEOUT, get_headers
from proxy_pool import create_session
from redfin_utils import request_with_retry

logger = logging.getLogger(__name__)

BASE_URL = "https://www.redfin.com/stingray/api/gis-filter-defaults"
USA_STATES_PATH = "usa_states.json"


def _fetch_region(session, headers, region_id):
    """Fetch one region with retries. Returns parsed data dict or None."""
    params = {"region_id": region_id, "region_type": 4}
    try:
        response = request_with_retry(
            session,
            "GET",
            BASE_URL,
            headers=headers,
            params=params,
            max_retries=REQUEST_RETRIES,
            backoff=REQUEST_RETRY_BACKOFF,
            timeout=REQUEST_TIMEOUT,
            benign_statuses={400},
        )
    except Exception as exc:
        logger.warning("region_id=%s failed after %s retries: %s", region_id, REQUEST_RETRIES, exc)
        return None

    # 400 = region_id does not exist — skip silently (no retry)
    if response.status_code == 400:
        return None

    text = response.text.strip()
    if "&&" in text:
        text = text.split("&&", 1)[1]

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        logger.debug("region_id=%s: invalid JSON", region_id)
        return None

    if data.get("resultCode") != 0:
        return None

    return data


def fetch_states():
    headers = get_headers()
    found_states = {}
    results = []

    for region_id in range(1, 80):
        session = create_session(worker_id=region_id)
        data = _fetch_region(session, headers, region_id)
        if not data:
            continue

        payload = data.get("payload", {})
        if payload.get("countryCode") != "US":
            continue

        state_id = payload.get("stateId")
        if state_id in found_states:
            continue

        found_states[state_id] = True
        results.append({
            "stateAbbreviation": payload.get("state"),
            "stateId": state_id,
            "stateName": payload.get("regionName"),
        })
        logger.info("Found %s (%s)", payload.get("regionName"), payload.get("state"))
        time.sleep(0.4)

    results.sort(key=lambda x: x["stateId"])
    return results


def save_states(states, path=USA_STATES_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(states, f, indent=2, ensure_ascii=False)


def load_states(path=USA_STATES_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    states = fetch_states()
    save_states(states)
    print(f"Done. Total states found: {len(states)}")


if __name__ == "__main__":
    main()
