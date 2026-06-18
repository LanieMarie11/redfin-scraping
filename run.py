"""
Full Redfin pipeline — one command runs all steps:

  1. Fetch latest US states from Redfin → usa_states.json
  2. Per state: fetch listing list → fetch details for new URLs → sync DB batch
  3. DB writer thread (separate): insert new for_sale listings, mark missing as not for sale

Usage:
    python run.py
    python run.py --skip-states   # use cached usa_states.json (no state refresh)
"""
import argparse
import importlib
import logging
import os
import sys
import time

from config import LOG_FILE, REDFIN_DETAIL_LIMIT, SAVE_TO_NEON, STATE_FETCH_DELAY, USE_PROXIES, WORKERS
from proxy_pool import create_session, get_proxies
from db_schema import ensure_schema
from db_writer import StateBatchDbWriter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)
_file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
_file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logging.getLogger().addHandler(_file_handler)

get_states = importlib.import_module("1_get_states")
properties_list = importlib.import_module("2_properties_list")
property_detail = importlib.import_module("3_property_detail")

USA_STATES_PATH = "usa_states.json"


def load_states(skip_fetch: bool):
    if skip_fetch:
        if not os.path.isfile(USA_STATES_PATH):
            logger.error("--skip-states set but %s not found", USA_STATES_PATH)
            sys.exit(1)
        logger.info("Step 1: Using cached %s (--skip-states)", USA_STATES_PATH)
        return get_states.load_states()

    logger.info("Step 1: Fetching latest US states from Redfin...")
    states = get_states.fetch_states()
    get_states.save_states(states)
    logger.info("Saved %s states to %s", len(states), USA_STATES_PATH)
    return states


def run_pipeline(skip_states: bool):
    states = load_states(skip_fetch=skip_states)
    states = sorted(states, key=lambda s: s["stateId"])

    if REDFIN_DETAIL_LIMIT is not None:
        logger.info("REDFIN_DETAIL_LIMIT=%s (applied per state)", REDFIN_DETAIL_LIMIT)

    db_writer = None
    if SAVE_TO_NEON:
        ensure_schema(property_detail.get_connection)
        db_writer = StateBatchDbWriter(property_detail.sync_state_to_db)
        db_writer.start()
        logger.info("DB writer thread started (sync per state)")
    else:
        logger.info("SAVE_TO_NEON=False — fetch only, no DB writes")

    if USE_PROXIES:
        get_proxies()

    total_listings = 0
    total_rows = 0
    total_skipped = 0
    total_already_in_db = 0

    logger.info("Step 2+3: Processing %s states with %s workers", len(states), WORKERS)

    for i, state in enumerate(states, 1):
        state_name = state["stateName"]
        state_abbr = state["stateAbbreviation"]
        logger.info("[%s/%s] %s (%s): fetching listing list...", i, len(states), state_name, state_abbr)

        list_session = create_session(worker_id=i - 1)
        result = properties_list.fetch_state_listings(state, list_session)

        if not result.success:
            logger.error(
                "[%s/%s] %s: listing fetch FAILED — %s (skipping DB sync)",
                i,
                len(states),
                state_name,
                result.error,
            )
            if STATE_FETCH_DELAY > 0:
                time.sleep(STATE_FETCH_DELAY)
            continue

        listings = result.listings
        fetched_urls = properties_list.fetched_urls_from_listings(listings)

        if not listings:
            logger.info("[%s/%s] %s: 0 listings from website (fetch succeeded)", i, len(states), state_name)
            if db_writer:
                db_writer.enqueue_state(state_abbr, state_name, [], fetched_urls)
            if STATE_FETCH_DELAY > 0:
                time.sleep(STATE_FETCH_DELAY)
            continue

        if REDFIN_DETAIL_LIMIT is not None:
            listings = listings[:REDFIN_DETAIL_LIMIT]
            fetched_urls = properties_list.fetched_urls_from_listings(listings)

        path = properties_list.save_state_listings(state, listings)
        total_listings += len(listings)
        logger.info(
            "[%s/%s] %s: saved %s listings -> %s",
            i, len(states), state_name, len(listings), path,
        )

        new_listings, in_db = property_detail.listings_needing_details(listings)
        total_already_in_db += in_db
        logger.info(
            "[%s/%s] %s: %s new to fetch (%s already in DB, %s on website)",
            i, len(states), state_name, len(new_listings), in_db, len(listings),
        )
        rows, skipped = property_detail.fetch_state_details(new_listings)
        total_rows += len(rows)
        total_skipped += skipped
        for_sale_count = sum(1 for r in rows if r.get("for_sale") is True)
        logger.info(
            "[%s/%s] %s: built %s rows (%s for_sale, %s fetch errors)",
            i, len(states), state_name, len(rows), for_sale_count, skipped,
        )

        if db_writer:
            db_writer.enqueue_state(state_abbr, state_name, rows, fetched_urls)
            logger.info("[%s/%s] %s: queued DB sync", i, len(states), state_name)

        if STATE_FETCH_DELAY > 0:
            time.sleep(STATE_FETCH_DELAY)

    if db_writer:
        logger.info("Waiting for DB writer to finish...")
        db_writer.shutdown()
        db_writer.join()
        if db_writer.errors:
            for state_name, exc in db_writer.errors:
                logger.error("DB sync failed for %s: %s", state_name, exc)
        logger.info(
            "DB writer done: %s states, inserted %s, marked not for sale %s, errors %s",
            db_writer.batches_done,
            db_writer.inserted_count,
            db_writer.marked_not_for_sale_count,
            len(db_writer.errors),
        )

    logger.info(
        "Pipeline complete. States=%s, listings=%s, already_in_db=%s, detail_rows=%s, fetch_errors=%s%s",
        len(states),
        total_listings,
        total_already_in_db,
        total_rows,
        total_skipped,
        (
            f", db_inserted={db_writer.inserted_count}, db_marked_not_for_sale={db_writer.marked_not_for_sale_count}"
            if db_writer
            else ""
        ),
    )


def main():
    parser = argparse.ArgumentParser(description="Run full Redfin scrape pipeline")
    parser.add_argument(
        "--skip-states",
        action="store_true",
        help="Skip state refresh; use existing usa_states.json",
    )
    args = parser.parse_args()
    run_pipeline(args.skip_states)


if __name__ == "__main__":
    main()
