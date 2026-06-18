-- Redfin listings table (same columns as land_updated_listings)
-- Run with: psql "$NEON_DATABASE_URL" -f redfin_schema.sql

CREATE TABLE IF NOT EXISTS redfin_updated_listings (
  id BIGSERIAL PRIMARY KEY,
  url TEXT NOT NULL,
  title TEXT,
  price NUMERIC(14, 2),
  acres DOUBLE PRECISION,
  latitude DOUBLE PRECISION,
  longitude DOUBLE PRECISION,
  address1 TEXT,
  address2 TEXT,
  city TEXT,
  state_abbreviation TEXT,
  state_name TEXT,
  zip TEXT,
  county TEXT,
  property_type JSONB,
  listed_date TEXT,
  description TEXT,
  activities JSONB,
  property_amenities JSONB,
  "mlsId" TEXT,
  apn TEXT,
  for_sale BOOLEAN,
  "createdAt" TIMESTAMPTZ NOT NULL DEFAULT now(),
  "updatedAt" TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT redfin_updated_listings_url_key UNIQUE (url)
);

CREATE INDEX IF NOT EXISTS redfin_updated_listings_state_zip_idx
  ON redfin_updated_listings (state_abbreviation, zip);

CREATE INDEX IF NOT EXISTS redfin_updated_listings_mlsid_idx
  ON redfin_updated_listings ("mlsId")
  WHERE "mlsId" IS NOT NULL AND "mlsId" <> '';

-- Migrate existing tables (must run before apn index)
ALTER TABLE redfin_updated_listings ADD COLUMN IF NOT EXISTS apn TEXT;

CREATE INDEX IF NOT EXISTS redfin_updated_listings_apn_idx
  ON redfin_updated_listings (apn)
  WHERE apn IS NOT NULL AND apn <> '';

CREATE OR REPLACE FUNCTION redfin_updated_listings_set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
  NEW."updatedAt" = now();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS redfin_updated_listings_updated_at ON redfin_updated_listings;
CREATE TRIGGER redfin_updated_listings_updated_at
  BEFORE UPDATE ON redfin_updated_listings
  FOR EACH ROW
  EXECUTE FUNCTION redfin_updated_listings_set_updated_at();
