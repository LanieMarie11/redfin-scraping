# Redfin Land Listings Scraper

A two-stage data pipeline that scrapes land and property listings from Redfin's internal APIs, normalizes the data, and optionally upserts it into a PostgreSQL (Neon) database. The schema aligns with Land.com's `land_listings` table for consistency across sources.

---

## Architecture Overview

```
┌─────────────────┐     ┌──────────────────────┐     ┌─────────────────────┐
│  usa_states.json │────▶│  2_properties_list   │────▶│ state_data/*.json  │
│  (state catalog) │     │  (GIS API scraper)    │     │ (per-state lists)  │
└─────────────────┘     └──────────────────────┘     └──────────┬──────────┘
                                        │                       │
                                        │                       ▼
                                        │              ┌─────────────────────┐
                                        │              │ state_data/         │
                                        │              │ 0_Redfin.json       │
                                        │              │ (merged, deduped)   │
                                        │              └──────────┬──────────┘
                                        │                         │
                                        ▼                         ▼
                              ┌─────────────────────────────────────────────┐
                              │           3_property_detail.py               │
                              │  (Detail APIs: above/below/mainHouse/etc.)   │
                              └──────────────────────┬──────────────────────┘
                                                     │
                    ┌────────────────────────────────┼────────────────────────────────┐
                    ▼                                ▼                                ▼
           ┌────────────────┐              ┌────────────────────┐              ┌──────────────┐
           │ row.json       │              │ redfin_data.log     │              │ Neon DB      │
           │ (last row)     │              │ (logging)           │              │ redfin_     │
           └────────────────┘              └────────────────────┘              │ listings     │
                                                                                └──────────────┘
```

---

## Data Pipeline

### Stage 1: Property List Discovery (`2_properties_list.py`)

**Purpose:** Fetch all available listing IDs and basic metadata per state via Redfin's GIS API.

**Input:**
- `usa_states.json` — List of US states with `stateId`, `stateAbbreviation`, `stateName`

**Process:**
1. For each state, call the GIS API with pagination:
   - `GET https://www.redfin.com/stingray/api/gis`
   - Params: `region_id=stateId`, `start=0|10000|20000...`, `num_homes=10000`

2. Parse responses (XSSI-style prefix `)]}'` stripped, JSON extracted)

3. Extract from `payload.homes`:
   - `mlsId`, `price`, `latitude`, `longitude`, `address`, `city`, `state`, `zip`, `url`
   - `propertyId`, `listingId`, `dataSourceId` (needed for detail API calls)
   - `listing_broker_name`, `listing_broker_phone`

4. Write per-state files: `state_data/{stateId}_{StateName}_{count}.json`

5. Merge all state files into `state_data/0_Redfin.json`, deduplicating by `url`

**Output:**
- `state_data/0_Redfin.json` — Full list of listings with IDs and basic fields

---

### Stage 2: Property Detail Enrichment (`3_property_detail.py`)

**Purpose:** For each listing, fetch detailed data from multiple Redfin APIs, then normalize and optionally save to the database.

**Input:**
- `state_data/0_Redfin.json` — Listing IDs and basic metadata from Stage 1

**Process:**
1. For each listing, call four detail APIs with the same params:
   - `propertyId`, `listingId`, `accessLevel=1`, `pageType=1`

   | API Endpoint | Purpose |
   |--------------|---------|
   | `aboveTheFold` | Title, photos |
   | `belowTheFold` | County, beds/baths, property type, amenities, history, broker info |
   | `mainHouseInfoPanelInfo` | Description, acres (lot size) |
   | `customerConversionInfo/onMarket` | (Optional) |

2. **`build_row()`** merges listing + API payloads into a normalized row:

   | Source | Fields |
   |--------|--------|
   | Listing (0_Redfin) | `url`, `mls_id`, `price`, `latitude`, `longitude`, `address1`, `city`, `state_abbreviation`, `state_name`, `zip` |
   | aboveTheFold | `title`, `photos` |
   | belowTheFold | `county`, `beds`, `baths`, `property_type`, `listing_date`, `directions`, `property_amenities`, `broker_contact_name`, `broker_company_name`, `broker_phone_numbers` |
   | mainHouseInfoPanelInfo | `description`, `acres` |

3. **Upsert** to `redfin_listings` (ON CONFLICT url DO UPDATE) when `SAVE_TO_NEON=True`

**Output:**
- `row.json` — Last processed row (for debugging)
- `redfin_data.log` — Log file (console + file)
- Neon DB `redfin_listings` (when `SAVE_TO_NEON=True`)

---

## File Structure

```
Redfin.com/
├── README.md
├── usa_states.json          # State catalog (used by Stage 1)
├── 1_get_states.py          # Optional: generate usa_states.json
├── 2_properties_list.py     # Stage 1: GIS API → property list
├── 3_property_detail.py     # Stage 2: Detail APIs → DB row
├── redfin_schema.sql        # PostgreSQL table definition
├── state_data/
│   ├── 0_Redfin.json        # Merged listing list (Stage 1 output)
│   ├── 1_Alabama_9292.json  # Per-state lists
│   └── ...
├── row.json                 # Last processed row (debug)
└── redfin_data.log          # Log output
```

---

## Usage

### Prerequisites

- Python 3.x
- `requests` (for HTTP)
- `psycopg2-binary` (for DB save)

```bash
pip install requests psycopg2-binary
```

### Run the Pipeline

**1. Stage 1 — Fetch property list**

```bash
python 2_properties_list.py
```

Produces `state_data/0_Redfin.json` and per-state files.

**2. Stage 2 — Fetch details and save**

```bash
# Dry run (no DB write)
# Set SAVE_TO_NEON = False in 3_property_detail.py

# Full run with DB save
python 3_property_detail.py
```

### Environment Variables

| Variable | Purpose |
|---------|---------|
| `NEON_DATABASE_URL` | PostgreSQL connection string (default in script) |
| `REDFIN_DETAIL_LIMIT` | Limit number of listings to process (e.g. `10` for testing) |

### Database Setup

```bash
psql "$NEON_DATABASE_URL" -f redfin_schema.sql
```

Creates `redfin_listings` with a unique index on `url` for upserts.

---

## Data Schema

The `redfin_listings` table mirrors Land.com's schema:

- **Core:** `url`, `mls_id`, `title`, `price`, `acres`, `latitude`, `longitude`, `address1`, `address2`, `city`, `state_abbreviation`, `state_name`, `zip`, `county`
- **Property:** `beds`, `baths`, `property_type`, `listing_date`, `description`, `directions`, `activities`, `property_amenities` (JSONB), `photos`, `property_media_data` (JSONB)
- **Broker:** `broker_url`, `broker_contact_name`, `broker_email`, `broker_phone_numbers` (JSONB), `broker_company_*`, `broker_description`, `broker_external_link`

---

## Logging

Logs go to both console and `redfin_data.log`:

- Format: `%(asctime)s [%(levelname)s] %(message)s`
- Date format: `%Y-%m-%d %H:%M:%S`
- Errors: `logger.exception()` used for DB failures (full traceback)

---

## Notes

- Redfin responses use XSSI-style prefixes (`)]}'`, `)]}\n`, `&&&`); both scripts strip these before parsing JSON.
- `url` is the unique key for upserts; duplicates are updated by URL.
- `property_amenities` is stored as a JSON object: `{ "Amenity Name": ["value1", "value2"], ... }`.
- `broker_phone_numbers` is stored as: `{ "Agent Number": "...", "Broker Number": "..." }`.
