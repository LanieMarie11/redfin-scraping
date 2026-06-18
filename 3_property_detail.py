"""
Stage 2: fetch property details and build rows for redfin_updated_listings.
DB writes are batched per state via db_writer.StateBatchDbWriter (see run.py).
"""
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import requests

from config import (
    DETAIL_MAX_CONCURRENT,
    DETAIL_REQUEST_DELAY,
    NEON_DATABASE_URL,
    REQUEST_RETRIES,
    REQUEST_RETRY_BACKOFF,
    REQUEST_TIMEOUT,
    WORKERS,
    get_headers,
)
from proxy_pool import create_session, warn_if_workers_exceed_proxies
from redfin_utils import normalize_listing_url, parse_redfin_response, request_with_retry

logger = logging.getLogger(__name__)

try:
    import psycopg2
    from psycopg2.extras import Json, execute_batch
except ImportError:
    psycopg2 = None
    Json = None
    execute_batch = None

_thread_local = threading.local()
_detail_semaphore = threading.Semaphore(DETAIL_MAX_CONCURRENT)

ABOVE_THE_FOLD_URL = "https://www.redfin.com/stingray/api/home/details/aboveTheFold"
BELOW_THE_FOLD_URL = "https://www.redfin.com/stingray/api/home/details/belowTheFold"
MAIN_HOUSE_INFO_URL = "https://www.redfin.com/stingray/api/home/details/mainHouseInfoPanelInfo"

DETAIL_URLS = (
    ("above", ABOVE_THE_FOLD_URL),
    ("below", BELOW_THE_FOLD_URL),
    ("main_house", MAIN_HOUSE_INFO_URL),
)

INSERT_SQL = """
INSERT INTO redfin_updated_listings (
    url, title, price, acres, latitude, longitude, address1, address2,
    city, state_abbreviation, state_name, zip, county,
    property_type, listed_date, description, activities, property_amenities,
    "mlsId", apn, for_sale
) VALUES (
    %(url)s, %(title)s, %(price)s, %(acres)s, %(latitude)s, %(longitude)s,
    %(address1)s, %(address2)s, %(city)s, %(state_abbreviation)s, %(state_name)s,
    %(zip)s, %(county)s, %(property_type)s, %(listed_date)s, %(description)s,
    %(activities)s, %(property_amenities)s, %(mlsId)s, %(apn)s, %(for_sale)s
)
ON CONFLICT (url) DO NOTHING
"""


def fetch_json(url, params, session):
    """Fetch one detail API endpoint with throttling and retries."""
    headers = get_headers()
    with _detail_semaphore:
        if DETAIL_REQUEST_DELAY > 0:
            time.sleep(DETAIL_REQUEST_DELAY)
        try:
            response = request_with_retry(
                session,
                "GET",
                url,
                headers=headers,
                params=params,
                max_retries=REQUEST_RETRIES,
                backoff=REQUEST_RETRY_BACKOFF,
                timeout=REQUEST_TIMEOUT,
                benign_statuses={400, 404},
            )
        except Exception as exc:
            logger.debug("fetch_json failed for %s: %s", url, exc)
            return None

    # 400/404 = listing or endpoint not found — do not retry
    if response.status_code in (400, 404):
        return None

    data = parse_redfin_response(response.content.decode("utf-8"))
    if data is None:
        logger.debug("fetch_json: unparseable response from %s", url)
    return data


def fetch_details_parallel(params, session):
    """Fetch all 3 detail endpoints sequentially (avoids 403 rate limits)."""
    above = fetch_json(ABOVE_THE_FOLD_URL, params, session)
    below = fetch_json(BELOW_THE_FOLD_URL, params, session)
    main_house = fetch_json(MAIN_HOUSE_INFO_URL, params, session)
    return above, below, main_house


def _is_for_sale(above):
    if not above or "payload" not in above:
        return None
    info = above["payload"].get("addressSectionInfo") or {}
    status = info.get("status") or {}
    token = (status.get("longerDefinitionToken") or "").lower()
    display = (status.get("displayValue") or "").lower()
    # print(token, display)
    if token == "active" or display == "active":
        return True
    if token == "sold" or display in ("sold", "closed"):
        return False
    return False


def _parse_acres_from_amenities(all_amenities):
    for key in ("Lot Acres", "Acreage", "ACREAGE", "LIST_160"):
        vals = all_amenities.get(key) or []
        if not vals:
            continue
        raw = str(vals[0]).replace(",", "").strip()
        m = re.match(r"^([\d.]+)", raw)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                pass
    return None


def _parse_apn(above, below, all_amenities=None):
    """APN from aboveTheFold, belowTheFold public records, or amenities."""
    if above and "payload" in above:
        apn = (above["payload"].get("addressSectionInfo") or {}).get("apn")
        if apn:
            return str(apn).strip()

    if below and "payload" in below:
        apn = ((below["payload"].get("publicRecordsInfo") or {}).get("basicInfo") or {}).get("apn")
        if apn:
            return str(apn).strip()

    if all_amenities:
        vals = all_amenities.get("APN") or []
        if vals and vals[0]:
            return str(vals[0]).strip()

    return None


def build_row(listing, above, below, main_house):
    title = None
    acres = None
    property_type = None
    listed_date = None
    description = None
    property_amenities = None
    county = None
    apn = None
    for_sale = _is_for_sale(above)

    if below and "payload" in below:
        for ev in below["payload"].get("propertyHistoryInfo", {}).get("events") or []:
            if ev.get("eventDescription") == "Listed":
                ms = ev.get("eventDate")
                if ms is not None:
                    try:
                        listed_date = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).date().isoformat()
                    except (ValueError, OSError, TypeError):
                        pass
                break

        pri = below["payload"].get("publicRecordsInfo") or {}
        county = pri.get("countyName")
        pt_name = (pri.get("basicInfo") or {}).get("propertyTypeName") or (
            (pri.get("latestListingInfo") or {}).get("propertyTypeName")
        )
        if pt_name:
            property_type = [pt_name]

        ai = below["payload"].get("amenitiesInfo") or {}
        all_amenities = {}
        for sg in ai.get("superGroups") or []:
            for ag in sg.get("amenityGroups") or []:
                for entry in ag.get("amenityEntries") or []:
                    name = entry.get("amenityName") or entry.get("referenceName")
                    vals = entry.get("amenityValues") or []
                    if name:
                        all_amenities[name] = [v for v in vals if v is not None]
        if all_amenities:
            property_amenities = all_amenities
            if acres is None:
                acres = _parse_acres_from_amenities(all_amenities)
            if apn is None:
                apn = _parse_apn(above, below, all_amenities)

    if apn is None:
        apn = _parse_apn(above, below)

    # print(apn)

    if main_house and "payload" in main_house:
        mh = main_house["payload"].get("mainHouseInfo") or {}
        remarks = [x.get("marketingRemark") for x in (mh.get("marketingRemarks") or []) if x.get("marketingRemark")]
        if remarks:
            description = "\n\n".join(remarks)
        if acres is None:
            for item in mh.get("selectedAmenities") or []:
                if item.get("header") == "Lot Size":
                    content = (item.get("content") or "").replace(",", "")
                    m = re.match(r"^([\d.]+)", content)
                    if m:
                        try:
                            acres = float(m.group(1))
                        except ValueError:
                            pass
                    break

    if above and "payload" in above:
        media = above["payload"].get("mediaBrowserInfo") or {}
        title = media.get("altTextForImage")

    url = normalize_listing_url(listing.get("url") or "")

    return {
        "url": url,
        "title": title,
        "price": listing.get("price"),
        "acres": acres,
        "latitude": listing.get("latitude"),
        "longitude": listing.get("longitude"),
        "address1": listing.get("address"),
        "address2": None,
        "city": listing.get("city"),
        "state_abbreviation": listing.get("state_abbreviation"),
        "state_name": listing.get("state_name"),
        "zip": listing.get("zip"),
        "county": county,
        "property_type": property_type,
        "listed_date": listed_date,
        "description": description,
        "activities": None,
        "property_amenities": property_amenities,
        "mlsId": str(listing.get("mlsId")) if listing.get("mlsId") is not None else None,
        "apn": apn,
        "for_sale": for_sale,
    }


def row_to_db_params(row):
    return {
        "url": row["url"],
        "title": row.get("title"),
        "price": row.get("price"),
        "acres": row.get("acres"),
        "latitude": row.get("latitude"),
        "longitude": row.get("longitude"),
        "address1": row.get("address1"),
        "address2": row.get("address2"),
        "city": row.get("city"),
        "state_abbreviation": row.get("state_abbreviation"),
        "state_name": row.get("state_name"),
        "zip": row.get("zip"),
        "county": row.get("county"),
        "property_type": Json(row.get("property_type")) if row.get("property_type") else None,
        "listed_date": row.get("listed_date"),
        "description": row.get("description"),
        "activities": Json(row.get("activities")) if row.get("activities") else None,
        "property_amenities": Json(row.get("property_amenities")) if row.get("property_amenities") else None,
        "mlsId": row.get("mlsId"),
        "apn": row.get("apn"),
        "for_sale": row.get("for_sale"),
    }


def get_connection():
    if not psycopg2:
        raise RuntimeError("Install psycopg2: pip install psycopg2-binary")
    if not NEON_DATABASE_URL:
        raise RuntimeError("NEON_DATABASE_URL is not set in .env")
    return psycopg2.connect(NEON_DATABASE_URL)


def get_thread_session():
    if not hasattr(_thread_local, "session"):
        _thread_local.session = create_session()
    return _thread_local.session


def fetch_listing_row(listing):
    """Fetch detail APIs for one listing and return a row dict, or None if skipped."""
    url = listing.get("url")
    property_id = listing.get("propertyId")
    listing_id = listing.get("listingId")
    if not url or property_id is None or listing_id is None:
        return None

    params = {"propertyId": property_id, "accessLevel": 1, "listingId": listing_id, "pageType": 1}
    session = get_thread_session()
    above, below, main_house = fetch_details_parallel(params, session)
    return build_row(listing, above, below, main_house)


def get_existing_urls(urls):
    """Return set of URLs that already exist in redfin_updated_listings."""
    if not urls:
        return set()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT url FROM redfin_updated_listings WHERE url = ANY(%s)",
                (list(urls),),
            )
            return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def listings_needing_details(listings):
    """
    Split listings into those not yet in DB (need detail fetch) vs already stored.
    Returns (new_listings, already_in_db_count).
    """
    from config import NEON_DATABASE_URL, SAVE_TO_NEON

    if not listings or not SAVE_TO_NEON or not NEON_DATABASE_URL or not psycopg2:
        return listings, 0

    url_to_listing = {}
    all_urls = []
    for listing in listings:
        url = normalize_listing_url(listing.get("url"))
        if url and url not in url_to_listing:
            url_to_listing[url] = listing
            all_urls.append(url)

    existing = get_existing_urls(all_urls)
    new_listings = [url_to_listing[u] for u in all_urls if u not in existing]
    return new_listings, len(existing)


def fetch_state_details(listings, workers=None):
    """Fetch details for listings. Returns (rows, skipped_count)."""
    workers = workers or WORKERS
    warn_if_workers_exceed_proxies(workers)
    rows = []
    skipped = 0

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(fetch_listing_row, listing) for listing in listings]
        for future in as_completed(futures):
            row = future.result()
            if row:
                rows.append(row)
            else:
                skipped += 1

    return rows, skipped


def sync_state_to_db(state_abbreviation, rows, fetched_urls, *, mark_missing_not_for_sale=True):
    """
    Per-state DB sync:
    - INSERT only new URLs where for_sale is True
    - SET for_sale=false for DB rows in this state not seen in the current website fetch
      (only when mark_missing_not_for_sale=True and the GIS fetch succeeded)
    Returns (inserted_count, marked_not_for_sale_count).
    """
    conn = get_connection()
    inserted = 0
    marked = 0
    try:
        fetched_set = [u for u in {normalize_listing_url(u) for u in fetched_urls} if u]
        candidates = [r for r in rows if r.get("for_sale") is True and r.get("url")]

        with conn.cursor() as cur:
            to_insert = []
            if candidates:
                candidate_urls = [r["url"] for r in candidates]
                cur.execute(
                    "SELECT url FROM redfin_updated_listings WHERE url = ANY(%s)",
                    (candidate_urls,),
                )
                existing = {row[0] for row in cur.fetchall()}
                to_insert = [r for r in candidates if r["url"] not in existing]

            if to_insert:
                execute_batch(
                    cur,
                    INSERT_SQL,
                    [row_to_db_params(r) for r in to_insert],
                    page_size=500,
                )
                inserted = len(to_insert)

            if fetched_set:
                cur.execute(
                    """
                    UPDATE redfin_updated_listings
                    SET for_sale = false
                    WHERE state_abbreviation = %s
                      AND for_sale IS DISTINCT FROM false
                      AND NOT (url = ANY(%s))
                    """,
                    (state_abbreviation, fetched_set),
                )
                marked = cur.rowcount
            elif mark_missing_not_for_sale:
                cur.execute(
                    """
                    UPDATE redfin_updated_listings
                    SET for_sale = false
                    WHERE state_abbreviation = %s
                      AND for_sale IS DISTINCT FROM false
                    """,
                    (state_abbreviation,),
                )
                marked = cur.rowcount

        conn.commit()
        return inserted, marked
    finally:
        conn.close()


def main():
    """Standalone: process per-state JSON files in state_data/."""
    import glob

    from config import REDFIN_DETAIL_LIMIT, SAVE_TO_NEON, STATE_DATA_DIR
    from db_writer import StateBatchDbWriter
    from importlib import import_module

    properties_list = import_module("2_properties_list")

    paths = sorted(
        p for p in glob.glob(os.path.join(STATE_DATA_DIR, "*.json"))
        if os.path.basename(p) != "0_Redfin.json"
    )
    if not paths:
        logger.warning("No state JSON files in %s. Run the pipeline first.", STATE_DATA_DIR)
        return

    db_writer = None
    if SAVE_TO_NEON:
        from db_schema import ensure_schema

        ensure_schema(get_connection)
        db_writer = StateBatchDbWriter(sync_state_to_db)
        db_writer.start()

    total_ok = 0
    total_skip = 0
    for path in paths:
        with open(path, encoding="utf-8") as f:
            listings = json.load(f)
        if not listings:
            continue

        state_name = listings[0].get("state_name") or "Unknown"
        state_abbr = listings[0].get("state_abbreviation") or ""
        if REDFIN_DETAIL_LIMIT is not None:
            listings = listings[:REDFIN_DETAIL_LIMIT]

        fetched_urls = properties_list.fetched_urls_from_listings(listings)
        new_listings, in_db = listings_needing_details(listings)
        logger.info(
            "Fetching details for %s: %s new (%s already in DB, %s total on website)",
            state_name,
            len(new_listings),
            in_db,
            len(listings),
        )
        rows, skipped = fetch_state_details(new_listings)
        total_ok += len(rows)
        total_skip += skipped

        if db_writer:
            db_writer.enqueue_state(state_abbr, state_name, rows, fetched_urls)
        else:
            logger.info("SAVE_TO_NEON=False, skipping DB for %s", state_name)

    if db_writer:
        db_writer.shutdown()
        db_writer.join()
        if db_writer.errors:
            logger.error("DB writer had %s batch errors", len(db_writer.errors))

    logger.info("Done. Rows built: %s, skipped: %s", total_ok, total_skip)


if __name__ == "__main__":
    main()
