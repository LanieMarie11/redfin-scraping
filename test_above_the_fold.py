"""
Test aboveTheFold API for a single listing from state_data/48_Wisconsin_7197.json.

Usage:
    python test_above_the_fold.py
    python test_above_the_fold.py --save
"""
import argparse
import json
import sys

import requests

from config import REQUEST_TIMEOUT, get_headers

ABOVE_THE_FOLD_URL = "https://www.redfin.com/stingray/api/home/details/aboveTheFold"
LISTING_FILE = "state_data/48_Wisconsin_7197.json"
LISTING_INDEX = 0  # first listing: Lot 31 Primrose Cir, Okauchee Lake WI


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


def main():
    parser = argparse.ArgumentParser(description="Test Redfin aboveTheFold API")
    parser.add_argument("--save", action="store_true", help="Write response to test_above_the_fold_response.json")
    parser.add_argument("--index", type=int, default=LISTING_INDEX, help="Listing index in JSON file")
    args = parser.parse_args()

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
    print("Request:")
    print(f"  URL:    {ABOVE_THE_FOLD_URL}")
    print(f"  Params: {json.dumps(params)}")
    print()

    session = requests.Session()
    r = session.get(
        ABOVE_THE_FOLD_URL,
        params=params,
        headers=get_headers(),
        timeout=REQUEST_TIMEOUT,
    )

    print(f"HTTP status: {r.status_code}")
    print(f"Raw length:  {len(r.content)} bytes")
    print()
    print("--- Raw response (first 500 chars) ---")
    raw = r.content.decode("utf-8", errors="replace")
    print(raw[:500])
    if len(raw) > 500:
        print("...")
    print()

    parsed = parse_redfin_response(raw)
    if parsed is None:
        print("ERROR: Could not parse JSON from response", file=sys.stderr)
        if args.save:
            with open("test_above_the_fold_raw.txt", "w", encoding="utf-8") as f:
                f.write(raw)
            print("Saved raw response to test_above_the_fold_raw.txt")
        sys.exit(1)

    print("--- Parsed JSON ---")
    print(json.dumps(parsed, indent=2, ensure_ascii=False))

    if args.save:
        out_path = "test_above_the_fold_response.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(parsed, f, indent=2, ensure_ascii=False)
        print()
        print(f"Saved parsed response to {out_path}")


if __name__ == "__main__":
    main()
