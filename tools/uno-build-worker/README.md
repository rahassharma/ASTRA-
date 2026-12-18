# UNO per-device build primitive (experimental)

This is a starting point for the proposed Admin workflow, **not a production
service and not firmware to install**. `build_one` takes a digest of the
checked-in UNO sketch or an administrator-uploaded compatible sketch, device ID, original enrollment token, Wi-Fi details,
release version and OTA CA certificate. It creates an isolated temporary sketch,
generates its header and invokes the locally installed Arduino CLI for UNO R4
WiFi. It returns a raw application BIN. Input is escaped as C bytes rather than
injected into source. Build output and errors are suppressed to avoid leaking
secrets. A parseable certificate is not proof it trusts the server.

**Secrets are embedded in the returned BIN**, and temporarily written in the
build directory. Ordinary temporary-directory deletion is not secure erasure.
The machine, filesystem, compiler, toolchain, libraries and build caches must be
trusted and isolated; use encrypted ephemeral storage and restrict access. A
successful compiler result does not make an OTA safe. Only synthetic credentials
are used in tests.

Durable mode accepts one UTF-8 `.ino` up to 512 KiB, not additional include
files or arbitrary compilation flags. The uploaded sketch must use the existing
ASTRA header interface and installed libraries, and can access device credentials.
Compiling a sketch cannot prove OTA or device compatibility. Uploaded source is
encrypted in the private PostgreSQL queue and authenticated by its SHA-256 digest.
User code and Arduino library build hooks
can execute code at build time; an internet-facing build service needs a separate
sandbox, limited resources, pinned toolchain/libraries, no ambient cloud keys or
network access, authenticated jobs and secure artifact transfer. The primitive alone provides none of those controls; the optional container
adapter below adds some isolation. The Admin flow integrates this primitive with
the vault, browser signing and staging. Durable queue mode is described below. It does not
recover original tokens from hashes, persist credentials, or prove BLE changes
survive OTA. Managed builds include BLE Wi-Fi provisioning and credential synchronization;
board RNG, BLE interoperability and data-flash persistence still require physical
verification. The supplied Wi-Fi remains embedded in the image as a fallback.

Run host tests: `python tools/uno-build-worker/test_worker.py`. GitHub Actions
also compiles two real images with synthetic identities and a synthetic CA;
these images are intentionally not uploaded as artifacts. The approved source
hash must be bound to a trusted job, not accepted from an untrusted build client.

The compiler receives only an allowlist of toolchain-related environment variables, not backend secrets. This is defense in depth, not isolation: a same-user compiler can still read files and process resources. Use a separately sandboxed worker with restricted filesystem and network access.

## Opt-in container sandbox

`make_context.py` creates a build context from the installed Arduino CLI, UNO
core, and an allowlist of libraries plus the fixed ASTRA sketch. Review inputs
and pin versions, base-image digest and dependencies before deployment. Do not
include private headers or credentials in any image/context. Build the image on
a host with Docker, for example:

```sh
python tools/uno-build-worker/make_context.py \
  --context /tmp/astra-worker-context \
  --arduino-cli "$(command -v arduino-cli)" \
  --arduino-data "$HOME/.arduino15" --arduino-libraries "$HOME/Arduino/libraries"
docker build -t astra-uno-worker /tmp/astra-worker-context
docker image inspect astra-uno-worker --format '{{.Id}}'
```

Set `ASTRA_MANAGED_BUILDER_MODE=container` and `ASTRA_WORKER_IMAGE` to the
reviewed `sha256:...` image ID in the backend's private environment, along with
the existing managed-builder and OTA settings. It fails closed if Docker or the
exact image is unavailable; it never pulls an image. Each compile runs in a
fresh non-root, read-only container with no network, dropped capabilities,
no-new-privileges, resource limits and tmpfs for generated headers and build
artifacts. Config flows only on stdin, and the raw BIN returns only on stdout;
logs are suppressed. The BIN still contains credentials and must be protected.

Docker isolation is **not** equivalent to a VM, and the host, daemon, backend,
image and toolchain remain trusted. Rootless/user-namespaced Docker, a dedicated
host, encrypted swap, patched kernel and restricted daemon access are strongly
recommended. This container mode uses a local Docker daemon; the independently hosted durable
queue mode below is separate and must be configured explicitly. Render
Free generally cannot be assumed to provide Docker. Browser signing and separate
`INSTALL` remain required. The image must be built again after an approved sketch or support-header
change. The uploaded `.ino` digest is checked separately, and the durable worker
pins a bundle hash over the built-in `.ino`, `wifi_ble.h`, `wifi_store.h`, worker
implementation and container entrypoint; the actual container checks the selected
sketch digest and fixed bundle before compiling the validated source bytes. The worker image and compiler
libraries are still separately trusted and must be reviewed/pinned. This bundle
protocol is incompatible with earlier worker images and queues using the old
single-file pin: rebuild and restart all workers together. Jobs queued or ready under the old single-file pin cannot be
claimed/staged by the new protocol; inspect and explicitly discard/rebuild them.
Never assume an old job was installed or automatically cancelled. No hardware
safety claim follows from compilation.

## Durable worker mode (independently hosted)

This mode provides a native PostgreSQL queue with concurrent `SKIP LOCKED`
claims, expiring fenced leases and encrypted build output. It does **not**
provision a cloud host or provide a server-side signing key by default. Optional worker-side automatic signing is
described below. A separate native fleet-table adapter is available experimentally, but is not deployed or yet
validated on the hosted services. Signing is performed either by the Admin
browser or the optional configured worker; INSTALL remains a separate confirmation. A deployment must first be security-reviewed
and tested with synthetic identities, including crash/restart and actual board
OTA/flash retention; do not use an unverified build on a field device.

1. Apply `03_Core_OS_App/supabase_build_queue.sql` on the private fleet database.
   It creates private tables with RLS and revokes API roles. Use TLS-verified,
   least-privileged private database connections; do not put credentials in code.
2. The web process needs `ASTRA_MANAGED_BUILDER=1`,
   `ASTRA_MANAGED_BUILDER_MODE=durable`, `ASTRA_BUILD_DATABASE_URL`,
   `ASTRA_FLEET_POSTGRES_URL`, `ASTRA_CREDENTIAL_VAULT_KEY`,
   `ASTRA_OTA_CA_PEM`, and `ASTRA_APPROVED_WORKER_IMAGE` (the reviewed local
   worker image ID, `sha256:...`), plus the existing signed-release storage and public key.
   An online compatible worker is required before it advertises build readiness.
3. A separately hosted Linux machine needs the same repository revision,
   PostgreSQL URLs, vault key, OTA CA and Firebase configuration (for Firebase
   devices). Install dependencies, build the network-isolated worker container
   described above and set both `ASTRA_WORKER_IMAGE` and
   `ASTRA_APPROVED_WORKER_IMAGE` to that exact immutable local image ID. The web
   process must use the same approved ID. Queue claims bind both this image ID
   and the source bundle; a mismatched profile cannot claim or stage its jobs.
   Workers with DB access remain trusted; this is not remote attestation.
   Start `python tools/uno-build-worker/run_durable_worker.py`. It can be run
   on demand in a Codespace, but a stopped or sleeping Codespace cannot build;
   a continuously available service needs a suitable supervised host instead.
   For the experimental native fleet, both worker and web process must also set
   `ASTRA_EXPERIMENTAL_NATIVE_FLEET=1` and use the same initialized native fleet
   database. Do not mix native and image-backed writers. Before advertising
   availability, the worker checks it can read both queue tables, has the
   PostgreSQL privileges needed for queue claims/heartbeats, and that the
   selected fleet backend is initialized and readable. This does not verify RLS policies,
   key compatibility, runtime availability or device credentials.
   Do not put the Docker socket in the web app. Keep credentials in a secret
   manager and worker access restricted; Docker is not a VM isolation boundary.
4. Optional automatic signing/staging: set `ASTRA_MANAGED_AUTO_STAGE=1` on
   **both** web and worker, and set worker-only `ASTRA_OTA_SIGNING_SEED` to the
   32-byte Ed25519 seed of the **existing** OTA signing key encoded as 64 hex
   characters. Set `ASTRA_OTA_PUBLIC_KEY` on the worker to the same public key
   used by the web service and boards. The worker refuses to start if they do
   not match. Do not generate a replacement key for installed boards: a new key
   cannot sign firmware for boards trusting the old one. A non-extractable
   browser key cannot be exported; its original private-key backup is needed.
   Store the seed as a host secret, never in Git, chat, build images or logs.
   This moves signing authority onto the worker; anyone controlling that worker
   or seed can sign firmware. The worker signs and stages approved builds while
   it runs, resumes ready jobs after restart, and defers failures for recovery.
   Staging is **not INSTALL**. Both modes still require the separate typed
   installation confirmation. Switching automatic mode changes the worker
   profile, so finish or inspect and rebuild older pending jobs first.
5. Durable mode requires a committed fleet release-registry entry before an OTA
   may be queued, offered or downloaded. This prevents an object left behind by
   an interrupted staging transaction from being treated as fully staged; a
   missing record invalidates an outstanding offer or ticket. Images staged before this
   guard was introduced must be re-staged with the same valid signature to create
   a registry entry before they can be queued; do not change the version/digest
   binding or bypass the anti-rollback checks. Manual BIN uploads are registered
   only after signature verification. This guard does not prove a prebuilt BIN
   contains the correct device credentials, and it does not eliminate the need for
   a verified backup or operator review. `ASTRA_REQUIRE_RELEASE_REGISTRY=1` can
   also enable this check for the local mode; default local mode remains compatible.
6. Admin submits all approved devices as one atomic durable queue batch. Up to
   four completed jobs are signed/staged concurrently while the browser is open
   in browser-signing mode. In automatic mode the worker signs and stages even
   after the browser closes; a stopped worker resumes when restarted. Return to
   **Updates → Recover builds** to inspect ready or staged jobs.
   Recovery lists 200 pending or staged jobs per page, with a stable cursor for
   older jobs; use Refresh newest to include jobs queued while paging. Selection
   is per page; staged jobs can be selected for a separate INSTALL review.
   More workers can claim different jobs concurrently. They fence stale results
   after a lease timeout; a killed worker's job may be retried after 20 minutes,
   up to three attempts. A completed image stays AES-GCM encrypted in PostgreSQL
   until signed/staged or discarded; staging removes its encrypted bytes. The
   queue contains no plaintext device token, Wi-Fi settings or header. New
   managed images also record their approved OTA CA fingerprint and connection
   host. Changes are checked at staging, queueing, offer and ticket download;
   stale jobs fail closed. Older staged images lack those new runtime pins and
   require separate operator review. Admin may
   explicitly discard queued, running, ready or failed builds in Recover builds.
   In Recover builds, use the separate **Delete** checkboxes and **Delete selected
   builds** to remove multiple ready or failed jobs after typing DELETE. Individual
   Delete also supports queued and building jobs; cancelling a running build fences
   its result but does not immediately terminate the compiler. Staged release
   objects are protected and are not removed by this queue cleanup. Ready image
   byte counts are not a measurement of database usage or plan quota. Discarded
   rows and uploaded sources remain; PostgreSQL space reclamation and backups may
   retain data, so quota reduction is not guaranteed to be immediate.
   Discard fences a running worker's result and removes any encrypted ready image;
   it does not terminate an already running compiler immediately or cancel an OTA
   that was already staged. There is no automatic expiry or secure-erasure
   guarantee for database storage/backups: plan retention and protect backups.
7. Back up the vault key securely: losing or changing it makes the encrypted
   credentials and pending build images unreadable. Database access and backups
   remain sensitive. Rotate keys only with a verified migration procedure.

### BLE provisioning in managed builds

Managed images enable `ASTRA_ENABLE_WIFI_PROVISIONING` together with credential
synchronization. Install Arduino Crypto 0.4.0 before creating the worker context;
the context requires the `Crypto` library. Rebuild the worker image and update
its exact image ID in both web and worker after upgrading. Existing queued builds
bound to an older image/source profile must be inspected and rebuilt. A real
board must already have a compatible initial firmware and authenticated token
before it can sync credentials or receive a managed build. Compiler/host tests
do not prove BLE, RNG or flash persistence on physical hardware.

For the configured on-demand Codespace, `tools/uno-build-worker/start_codespace.sh`
checks required secrets and reuses the existing `astra-uno-worker` image by its
exact ID, after checking the bundled source matches the checkout. It remembers
that ID in `~/.astra-worker-image-id` for later restarts. The first run without
an image builds one. If the saved image disappears or its source differs, the
script stops rather than silently changing the ID. To deliberately build a new
image, run `ASTRA_REBUILD_WORKER=1 tools/uno-build-worker/start_codespace.sh`;
then update Render's `ASTRA_APPROVED_WORKER_IMAGE` and redeploy if the ID changed.
A deleted Codespace may lose both its Docker image and the saved ID; this local
reuse does not provide a persistent image registry. The script does not configure
Render or restore device credentials. Keep the Codespace running while work is
queued; it stops building when the host sleeps.

### Parallel build slots

The durable worker uses one build slot by default. On a host with sufficient
CPU and memory, set `ASTRA_WORKER_CONCURRENCY` to an integer from 1 to 8 before
starting the worker. Each slot claims a different fenced queue job and launches
an isolated compiler container (up to 1 GiB each); do not set a slot count
higher than the host can sustain. Additional worker hosts may also claim from
the same queue. The signing/staging loop and liveness heartbeat run separately
from the build slots, so a long compilation does not delay staging completed
jobs. Stopping a worker waits for its active builds to finish; abrupt shutdown
is handled by the existing lease expiration and retry. This improves throughput
but does not guarantee a completion time for 1,000 builds.

### Uploaded sketch activation

Apply the additive `uno_build_sources` and `source_ref` statements from
`supabase_build_queue.sql` before using this version. Build and start the new
worker image from the same repository revision as the backend; configure its
new immutable image ID in Render's `ASTRA_APPROVED_WORKER_IMAGE` and redeploy.
Old-image workers cannot claim jobs under the new bundle pin. This feature does
not validate firmware behavior, prove BLE/OTA compatibility or provide new
Arduino libraries. Use the separate INSTALL review and test on a compatible
board before wider rollout.

#### Diagnosing a deferred automatic stage

The build is complete but is not staged or installed. The worker retains the encrypted image and retries previously authorized jobs; **Updates → Recover builds** identifies recognized failures without displaying secrets. For a Wi-Fi revision, host, certificate or approved profile change, review the current settings and rebuild rather than bypassing the safety check. For a version conflict, choose a new version after reviewing the existing release. For storage or signing failures, repair the worker's private storage, permissions or existing matching signing configuration; never generate a replacement signing key for already-deployed boards. An unexpected error remains generic to avoid exposing credentials. Deploy the updated `durable_build.py` to the **worker** and restart it before expecting detailed messages. This change does not itself stage or install an existing job.
