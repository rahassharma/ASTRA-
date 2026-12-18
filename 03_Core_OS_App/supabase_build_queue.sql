-- Native, private queue for isolated UNO workers. No credentials in queue rows;
-- completed device-specific images are encrypted before writing to PostgreSQL.
CREATE SCHEMA IF NOT EXISTS astra_private;
REVOKE ALL ON SCHEMA astra_private FROM PUBLIC, anon, authenticated, service_role;
CREATE TABLE IF NOT EXISTS astra_private.uno_build_jobs (
  id text PRIMARY KEY CHECK (id ~ '^[a-f0-9]{32}$'),
  device text NOT NULL CHECK (device ~ '^[A-Za-z0-9_-]{1,64}$'),
  target text NOT NULL, source_digest text NOT NULL, revision bigint NOT NULL CHECK (revision >= 0),
  ping_host text, ca_fingerprint text NOT NULL,
  state text NOT NULL CHECK (state IN ('queued','building','ready','failed','staged','discarded')),
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  attempts integer NOT NULL DEFAULT 0, lease_id text, lease_until timestamptz,
  digest text, size integer, nonce bytea, image bytea, error text
);
CREATE INDEX IF NOT EXISTS uno_build_due ON astra_private.uno_build_jobs(state,created_at);
CREATE TABLE IF NOT EXISTS astra_private.uno_build_workers (
  id text PRIMARY KEY, source_digest text NOT NULL, ca_fingerprint text NOT NULL,
  last_seen timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE astra_private.uno_build_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE astra_private.uno_build_workers ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON astra_private.uno_build_jobs FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON astra_private.uno_build_workers FROM PUBLIC, anon, authenticated, service_role;

-- Uploaded sketches are encrypted with the shared credential-vault key.
-- Existing jobs have a NULL source_ref and retain the checked-in source.
CREATE TABLE IF NOT EXISTS astra_private.uno_build_sources (
  digest text PRIMARY KEY CHECK (digest ~ '^[a-f0-9]{64}$'),
  nonce bytea NOT NULL, source bytea NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE astra_private.uno_build_sources ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON astra_private.uno_build_sources FROM PUBLIC, anon, authenticated, service_role;
ALTER TABLE astra_private.uno_build_jobs ADD COLUMN IF NOT EXISTS source_ref text REFERENCES astra_private.uno_build_sources(digest);

-- A worker may sign only a ready digest explicitly approved by an admin.
ALTER TABLE astra_private.uno_build_jobs ADD COLUMN IF NOT EXISTS sign_digest text;
ALTER TABLE astra_private.uno_build_jobs ADD COLUMN IF NOT EXISTS header_overrides text NOT NULL DEFAULT '';
ALTER TABLE astra_private.uno_build_jobs ADD COLUMN IF NOT EXISTS wifi_nonce bytea;
ALTER TABLE astra_private.uno_build_jobs ADD COLUMN IF NOT EXISTS wifi_override bytea;
ALTER TABLE astra_private.uno_build_jobs DROP CONSTRAINT IF EXISTS uno_build_jobs_revision_check;
ALTER TABLE astra_private.uno_build_jobs ADD CONSTRAINT uno_build_jobs_revision_check CHECK (revision >= 0);
