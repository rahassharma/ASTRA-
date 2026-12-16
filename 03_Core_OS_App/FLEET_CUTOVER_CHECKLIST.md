# Managed compiler: fleet-storage cutover preparation

**Status: not approved for production cutover.** This checklist does not perform
migration, initialize a database, create credentials, or deploy a worker. The
current PostgreSQL fleet image serializes writes and is limited to 64 MiB. It
is not the intended native-table, fleet-scale solution. A Codespace is temporary
and may stop without warning; use synthetic credentials until a security review.

## Native-table implementation in progress

An opt-in native PostgreSQL adapter now exists behind
`ASTRA_EXPERIMENTAL_NATIVE_FLEET=1` together with `ASTRA_FLEET_POSTGRES_URL`.
It is **not deployed or ready for live cutover**. The worker must use the same
backend flag and fleet database as the web process; the queue remains separate.
The adapter does not initialize or fall back to a local fleet. The experimental
schema and `init_native_fleet.py` have only been tested with synthetic local
PostgreSQL; hosted permissions and migration remain unverified. PostgreSQL
serialization conflicts are retried automatically only for the database portion
of a heartbeat, after confirmed rollback; other operations can fail and need
state reconciliation rather than blind retries. Local tests include 1,000
synthetic device check-ins, signed OTA and a synthetic durable-worker cycle;
these do not establish hosted throughput, deployment or hardware behavior.

## Current situation

- The Render `soilsense` screenshot showed branch commit `7eea2e9` live. It did
  not show the durable builder, fleet DB URL, or vault key among the listed
  environment variables. A screenshot cannot establish all effective settings.
- The private Supabase image and build queue tables were created previously;
  their existence does not mean the fleet image is initialized or contains live
  devices. Never use `--empty` to migrate an existing fleet.
- Firebase can be a source of some device/account state, **not a proven complete
  backup** of OTA jobs, single-use grants, history, encrypted credentials, push
  subscriptions or all fleet records. Establish the authoritative data sources.
- Current local SQLite on a free ephemeral host may be inaccessible to the
  operator or lost on restart. Do not restart, redeploy, or alter settings before
  determining how to make a consistent backup and restore it. The Codespace's
  checkout is a separate machine and does not contain Render's fleet database.

## Native initialization (synthetic rehearsal only)

`init_native_fleet.py` can initialize a new native schema from a local SQLite
fleet (`--sqlite PATH`), an initialized image in the target PostgreSQL database
(`--fleet-image`), or a completely new empty fleet (`--empty`). It reads the
PostgreSQL URL from `ASTRA_FLEET_POSTGRES_URL`; never put a URL or secret in the
command line or a log. SQLite is copied into memory using the SQLite backup API,
including committed WAL; it does not write a backup file. Native tables and
copied rows are committed together, existing native schemas are never replaced,
and all copied rows are checked. `--empty` imports **no existing devices or
history**. Stop all old writers before taking the source snapshot and leave them
stopped: writes made to the old store afterward will not appear in the new one.
This code has not yet been validated on the hosted Supabase/Render services.

## Before scheduling a migration

1. Identify every writer and reader, existing DB path, authoritative Firebase
   source, release artifact storage, and current vault/signing-key situation.
   Never retrieve secrets into chat, logs, screenshots, Git or public files.
2. Determine a supported way to stop **all** writers and take a verified,
   encrypted, self-contained SQLite backup using SQLite's backup API, including
   all committed WAL contents. A raw copy of the `.sqlite3` file while writers
   run is not a consistent backup. For an operator with secure host access,
   `backup_fleet_sqlite.py SOURCE DESTINATION` creates a new owner-only,
   self-contained SQLite backup using SQLite's backup API and refuses overwrite.
   Run it on the actual host, with the SQLite file and its WAL accessible; a
   Codespace copy is not the Render fleet. Choose a private destination outside
   the checkout, transfer and retain it encrypted, and independently verify a
   restore. The backup reflects a consistent point in time but does not stop
   subsequent writes; a final cutover still requires stopping all writers first.
   Render Free shell/backup availability must be verified separately; do not
   assume shell or a persistent disk exists. This tool does not provide remote
   access, deploy itself, or solve ephemeral host storage.
3. Rehearse on an isolated environment and a synthetic backup. Test restore,
   matching record counts, OTA state, Firebase reconciliation and one-use
   grants. No device flash and no real `INSTALL` in the rehearsal.
4. Run `python 03_Core_OS_App/fleet_migration_preflight.py /private/path/to/backup`
   **only on a self-contained offline backup**, not the live database. It checks
   SQLite integrity, selected counts, FK errors and the current image size limit;
   it outputs counts only. It cannot prove completeness, decryptability, WAL
   inclusion, business consistency, scalability or restore success. Keep even
   aggregate output private if fleet counts are sensitive. The import CLI also
   invokes this preflight and refuses backups with sidecars, foreign-key errors,
   a failed integrity check, or a size beyond the limit. This check is not a
   substitute for stopping writers or verifying backup completeness.
5. Verify the target image is uninitialized and back up the target database.
   Import is insert-only, but don't use a production target for rehearsal. Check
   the database role is least privileged and uses verified TLS. Server and
   worker need matching vault key, CA, approved source and database configuration.
   Existing token hashes cannot recover lost tokens; missing Wi-Fi/token vault
   entries require authenticated device sync or re-enrollment as appropriate.
6. Verify signed OTA storage and public signing key, browser signing-key backup,
   DNS/TLS and worker isolation. Codespaces secrets are accessible to processes
   in that environment; do not expose real device credentials until host security
   and trusted repository/dependencies have been reviewed.

## Cutover only after explicit approval

- Announce downtime; stop all old writers and the worker, capture a final verified
  backup and keep the old service stopped. Obtain a separate copy of a proven
  restore plan. Take care not to interrupt in-flight OTA offers or grants.
- Run preflight on the final backup; import it once using the documented
  `init_postgres_fleet.py --import-sqlite ...` command. Do not overwrite an
  existing target image or create an empty fleet. Keep secrets in host secret
  settings and synchronize key material securely, not through chat.
- Start one new backend against the imported image and check records, owner
  authorization, key compatibility and device heartbeat before enabling worker
  access. Perform a synthetic build; do not issue a real `INSTALL` without a
  separate approval. Monitor errors and retain the backup.
- Record the cutover time and every subsequent write. A rollback after the new
  store accepts writes **cannot simply switch to the old SQLite backup**: that
  would lose new events, token changes, OTA grants or status. Stop all writers,
  preserve the new database, and reconcile/export changes using a tested plan.
  No automated reverse migration or zero-loss rollback currently exists.

## Blocking items before actual integration

- An operator-accessible, verified backup/restore method for the running fleet.
- A migration rehearsal and rollback/reconciliation plan.
- Native scalable fleet storage and concurrency/load testing (the current
  single-row image is an interim limitation, not a 1,000-device solution).
- Secure deployment/configuration of the backend and Codespace worker, and
  verified credential recovery for existing devices.
- Hardware verification of provisioning, persistent credentials and OTA safety.
