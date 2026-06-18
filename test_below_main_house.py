"""
Test belowTheFold and mainHouseInfoPanelInfo APIs for a single listing.

Default listing: first entry in state_data/48_Wisconsin_7197.json (Lot 31 Primrose Cir).

Usage:
    python test_below_main_house.py
    python test_below_main_house.py --save
    python test_below_main_house.py --below-only
    python test_below_main_house.py --main-only
"""
import argparse
import json
import sys

import requests

from config import REQUEST_TIMEOUT, get_headers

BELOW_THE_FOLD_URL = "https://www.redfin.com/stingray/api/home/details/belowTheFold"
MAIN_HOUSE_INFO_URL = "https://www.redfin.com/stingray/api/home/details/mainHouseInfoPanelInfo"
LISTING_FILE = "state_data/48_Wisconsin_7197.json"
LISTING_INDEX = 0


def parse_redfin_response(text):
    if not text:
        return None
    text = text.strip()
    for prefix in (")]}'", ")]}\n", "&&&"):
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


def fetch_and_print(name, url, params, session, save_path=None, raw_path=None):
    print("=" * 60)
    print(name)
    print("=" * 60)
    print(f"URL:    {url}")
    print(f"Params: {json.dumps(params)}")
    print()

    r = session.get(url, params=params, headers=get_headers(), timeout=REQUEST_TIMEOUT)
    raw = r.content.decode("utf-8", errors="replace")

    print(f"HTTP status: {r.status_code}")
    print(f"Raw length:  {len(r.content)} bytes")
    print()
    print("--- Raw response (first 500 chars) ---")
    print(raw[:500])
    if len(raw) > 500:
        print("...")
    print()

    parsed = parse_redfin_response(raw)
    if parsed is None:
        print(f"ERROR: Could not parse JSON from {name} response", file=sys.stderr)
        if raw_path:
            with open(raw_path, "w", encoding="utf-8") as f:
                f.write(raw)
            print(f"Saved raw response to {raw_path}")
        return False

    print("--- Parsed JSON ---")
    print(json.dumps(parsed, indent=2, ensure_ascii=False))

    if save_path:
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(parsed, f, indent=2, ensure_ascii=False)
        print()
        print(f"Saved parsed response to {save_path}")

    print()
    return True


def main():
    parser = argparse.ArgumentParser(description="Test Redfin belowTheFold & mainHouseInfoPanelInfo APIs")
    parser.add_argument("--save", action="store_true", help="Write parsed responses to JSON files")
    parser.add_argument("--index", type=int, default=LISTING_INDEX, help="Listing index in JSON file")
    parser.add_argument("--below-only", action="store_true", help="Only call belowTheFold")
    parser.add_argument("--main-only", action="store_true", help="Only call mainHouseInfoPanelInfo")
    args = parser.parse_args()

    run_below = not args.main_only
    run_main = not args.below_only

    with open(LISTING_FILE, encoding="utf-8") as f:
        listings = json.load(f)
    listing = listings[args.index]

    params = {
        "propertyId": listing["propertyId"],
        "accessLevel": 1,
        "listingId": listing["listingId"],
        "pageType": 1,
    }

    print("Listing:")
    print(json.dumps(listing, indent=2))
    print()

    session = requests.Session()
    ok = True

    if run_below:
        ok &= fetch_and_print(
            "belowTheFold",
            BELOW_THE_FOLD_URL,
            params,
            session,
            save_path="test_below_the_fold_response.json" if args.save else None,
            raw_path="test_below_the_fold_raw.txt" if args.save else None,
        )

    if run_main:
        ok &= fetch_and_print(
            "mainHouseInfoPanelInfo",
            MAIN_HOUSE_INFO_URL,
            params,
            session,
            save_path="test_main_house_info_response.json" if args.save else None,
            raw_path="test_main_house_info_raw.txt" if args.save else None,
        )

    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
