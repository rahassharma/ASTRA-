-- Experimental single-row fleet store. Private schema is not exposed by PostgREST.
-- No data migration, initialization or app cutover is performed by this migration.
CREATE SCHEMA IF NOT EXISTS astra_private;
REVOKE ALL ON SCHEMA astra_private FROM PUBLIC, anon, authenticated, service_role;
CREATE TABLE IF NOT EXISTS astra_private.fleet_image (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  image bytea NOT NULL CHECK (octet_length(image) BETWEEN 1 AND 67108864),
  updated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE astra_private.fleet_image ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON astra_private.fleet_image FROM PUBLIC, anon, authenticated, service_role;
