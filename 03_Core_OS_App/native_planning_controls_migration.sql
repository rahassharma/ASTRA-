-- Apply once as the native fleet schema owner BEFORE setting
-- ASTRA_ENABLE_PLANNING_CONTROLS=1. Existing rows are preserved.
BEGIN;
SET LOCAL search_path = astra_fleet_v1, pg_catalog;
CREATE TABLE IF NOT EXISTS crop_planning_controls (
 crop TEXT PRIMARY KEY, revision BIGINT NOT NULL, config TEXT NOT NULL, updated BIGINT NOT NULL
);
REVOKE ALL ON crop_planning_controls FROM PUBLIC;
COMMIT;
