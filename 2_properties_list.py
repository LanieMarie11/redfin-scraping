"""Stage 1: fetch property lists per state from Redfin GIS API."""

import json

import logging

import os

import time

from dataclasses import dataclass



import requests



from config import (

    PAGE_SIZE,

    REQUEST_RETRIES,

    REQUEST_RETRY_BACKOFF,

    REQUEST_TIMEOUT,

    STATE_DATA_DIR,

    get_headers,

)

from proxy_pool import create_session
from redfin_utils import normalize_listing_url, parse_redfin_response, request_with_retry



logger = logging.getLogger(__name__)



BASE_URL = "https://www.redfin.com/stingray/api/gis"

DEFAULT_PARAMS = {"al": 1, "mpt": 99, "uipt": 5, "num_homes": PAGE_SIZE, "region_type": 4}





@dataclass

class FetchStateResult:

    listings: list

    success: bool

    error: str | None = None





def extract_listings(data, state_name):

    homes = (data or {}).get("payload", {}).get("homes") or []

    records = []

    for h in homes:

        mls = h.get("mlsId") or {}

        price_obj = h.get("price") or {}

        lat_long = (h.get("latLong") or {}).get("value") or {}

        street = (h.get("streetLine") or {}).get("value") or ""

        broker = h.get("listingBroker") or {}

        records.append({

            "mlsId": mls.get("value"),

            "price": price_obj.get("value"),

            "latitude": lat_long.get("latitude"),

            "longitude": lat_long.get("longitude"),

            "address": street,

            "city": h.get("city"),

            "state_abbreviation": h.get("state"),

            "state_name": state_name,

            "zip": h.get("zip"),

            "url": h.get("url"),

            "propertyId": h.get("propertyId"),

            "listingId": h.get("listingId"),

            "dataSourceId": h.get("dataSourceId"),

            "listing_broker_name": broker.get("name"),

            "listing_broker_phone": broker.get("phone"),

        })

    return records





def fetched_urls_from_listings(listings):

    """Normalized unique URLs from a state's GIS listing list."""

    seen = set()

    urls = []

    for listing in listings:

        url = normalize_listing_url(listing.get("url"))

        if url and url not in seen:

            seen.add(url)

            urls.append(url)

    return urls





def _fetch_gis_page(session, headers, params):

    """Fetch one GIS page with retries. Returns (data dict, error message)."""

    region_id = params.get("region_id")

    last_error = None



    for attempt in range(1, REQUEST_RETRIES + 1):

        try:

            response = request_with_retry(

                session,

                "GET",

                BASE_URL,

                headers=headers,

                params=params,

                max_retries=1,

                backoff=REQUEST_RETRY_BACKOFF,

                timeout=REQUEST_TIMEOUT,

                benign_statuses={400, 404},

            )

        except Exception as exc:

            last_error = str(exc)

            if attempt < REQUEST_RETRIES:

                wait = REQUEST_RETRY_BACKOFF * attempt

                logger.warning(

                    "GIS request failed for region_id=%s start=%s (attempt %s/%s): %s — retrying in %ss",

                    region_id,

                    params.get("start"),

                    attempt,

                    REQUEST_RETRIES,

                    exc,

                    wait,

                )

                time.sleep(wait)

                continue

            return None, last_error



        if response.status_code in (400, 404):

            return None, f"HTTP {response.status_code}"



        data = parse_redfin_response(response.content.decode("utf-8").strip())

        if data is not None and data.get("resultCode") == 0:

            return data, None



        if data is None:

            last_error = (

                f"unparseable response (HTTP {response.status_code}, "

                f"{len(response.content)} bytes)"

            )

        else:

            last_error = (

                f"API resultCode={data.get('resultCode')} "

                f"({data.get('errorMessage') or 'no message'})"

            )



        if attempt < REQUEST_RETRIES:

            wait = REQUEST_RETRY_BACKOFF * attempt

            logger.warning(

                "GIS page failed for region_id=%s start=%s (attempt %s/%s): %s — retrying in %ss",

                region_id,

                params.get("start"),

                attempt,

                REQUEST_RETRIES,

                last_error,

                wait,

            )

            time.sleep(wait)



    return None, last_error





def fetch_state_listings(state, session=None):

    """Fetch all listings for one state. Returns FetchStateResult."""

    sess = session if session is not None else create_session()

    headers = get_headers()

    state_id = state["stateId"]

    state_name = state["stateName"]

    all_listings = []

    start = 0



    while True:

        params = {**DEFAULT_PARAMS, "region_id": state_id, "start": start}

        data, err = _fetch_gis_page(sess, headers, params)

        if data is None:

            if start == 0:

                logger.error(

                    "GIS fetch failed for %s (region_id=%s): %s",

                    state_name,

                    state_id,

                    err,

                )

                return FetchStateResult([], False, err)

            logger.warning(

                "GIS pagination failed for %s at start=%s: %s — keeping %s listings",

                state_name,

                start,

                err,

                len(all_listings),

            )

            break



        listings = extract_listings(data, state_name)

        all_listings.extend(listings)

        if len(listings) < PAGE_SIZE:

            break

        start += PAGE_SIZE



    return FetchStateResult(all_listings, True, None)





def save_state_listings(state, listings):

    """Write per-state JSON file. Returns path or None if empty."""

    if not listings:

        return None

    os.makedirs(STATE_DATA_DIR, exist_ok=True)

    safe_state_name = state["stateName"].replace(" ", "-")

    out_path = os.path.join(

        STATE_DATA_DIR,

        f"{state['stateId']}_{safe_state_name}_{len(listings)}.json",

    )

    with open(out_path, "w", encoding="utf-8") as f:

        json.dump(listings, f, indent=2, ensure_ascii=False)

    return out_path





def main():

    from importlib import import_module



    states_mod = import_module("1_get_states")

    states = states_mod.load_states()

    total = 0

    for i, state in enumerate(states):
        session = create_session(worker_id=i)
        result = fetch_state_listings(state, session)

        if not result.success:

            print(f"FAILED {state['stateName']}: {result.error}")

            continue

        path = save_state_listings(state, result.listings)

        if path:

            total += len(result.listings)

            print(

                f"Saved {state['stateName']} ({state['stateAbbreviation']}) -> "

                f"{path} ({len(result.listings)} listings)"

            )



    print(f"Total listings scraped: {total}")





if __name__ == "__main__":

    main()

