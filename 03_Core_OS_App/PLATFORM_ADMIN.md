# ASTRA platform administration

For direct device check-ins that survive Render sleep or filesystem loss, see [Firebase device check-ins](FIREBASE_PINGS.md). The remaining instructions describe the Core channel and shared portal requirements.

## Activate on the existing ASTRA service

**This repository is not a deployment.** Use the existing Render service to preserve the Core OS, Android WebView and UNO host (`astra-1-uf7q.onrender.com`). Do not expose a folder with a static HTTP server. The separate offline preview never contacts production. Take a backup before changing the existing service or applying any SQL.

1. Run **ASTRA platform checks** on the branch before releasing. It tests Python and attempts both board builds with test-only definitions and the Android debug build. These builds are not production firmware. Locally use Python 3.11 and `python -m pip install -r requirements.txt`, then `python -m unittest test_admin test_fleet test_live` from `03_Core_OS_App`.
2. Check `public.soilsense_workflows` in the Supabase project already configured in Core. Confirm a unique `user_id`, JSON `payload`, `phone`, `updated_at` and owner-only row-level policies. `supabase_workflows.sql` is a reviewable setup script; do not blindly replace existing policies. Do not paste credentials into chat, source control or the admin page.
3. Configure the **existing service** with root directory `03_Core_OS_App`, build `python -m pip install -r requirements.txt`, start `python run_production.py`, health check `/api/status`, a single instance and a persistent disk mounted at `/var/data`. If retaining repository root instead, prefix both commands with `cd 03_Core_OS_App && `. Do not mount over the source tree. If the current plan does not support durable disks, provision storage before deploying. Runtime SQLite, history and OTA artifacts are not included in Git.
4. Set secrets in the service environment: `ASTRA_ADMIN_SECRET` (at least 32 random characters), `SUPABASE_SERVICE_ROLE_KEY` (server only), `ASTRA_FLEET_DB=/var/data/astra-fleet.sqlite3`. Set `ASTRA_ALLOW_NEW_FLEET=1` **only for first initialization**, then remove it and restart to verify the DB survives. Missing storage must fail startup, not silently replace all enrollment records. Configure HTTPS, rate limits, and restricted operator access to `/admin` and `/api/admin/*` at the edge. Never log request bodies, authorization headers or release ticket paths.
5. For a protected Firebase Realtime Database, mount a read-only scoped Google service-account secret file and set `GOOGLE_APPLICATION_CREDENTIALS` to its private path. Without it the adapter attempts the existing monitor's read access only. Do not open database rules. **Core connections** checks the two database paths, account directory and workflow table, reports the last successful import, shows account-session counts, and pages through readings and decisions. This is a read-only projection, not a bulk copy. Older records without reliable IDs stay unassigned. A Firebase ID is a label, not proof of device identity. Legacy Firebase writers and monitors have their own access requirements; review their rules separately.
6. Deploy the reviewed revision. Sign in at `https://astra-1-uf7q.onrender.com/admin` **after deployment**. Check **Core connections**. Missing primary farms import at startup and every 15 minutes (`ASTRA_WORKFLOW_SYNC=0` disables that job). Use two staging users to confirm account isolation, support messages and advisory actions. Check enrolled hardware before moving from staging to live. Rebuild and distribute the Android client for its updated origin restrictions; existing WebViews receive the server UI when reopened.
7. `run_production.py` requires authenticated Core POST requests for analysis, readings, advisories and watering. The old anonymous `/api/sensor-reading` sketch will no longer feed that service. Plan the migration before switching it on. The existing BLE profile and phone control paths are not replaced by Wi-Fi admin telemetry. Each account has one primary Core analysis workflow, even if it owns additional farms. BLE samples are scoped to the signed-in account, not authenticated as a specific board. Session progress persists; active watering overrides and pending timers live in memory, reset after process restart or one hour of account inactivity, and are evaluated on the next signed-in poll. Never use the console as an emergency stop. Owner verification is cached for up to 30 seconds. Back up the SQLite database before rollback, and restore the previous revision and volume together if necessary.

## Optional signed OTA installation

**Not advertised** is not a server switch. The running sketch must include the installer. Flash once by USB with `#define ASTRA_ENABLE_OTA 1`, `ASTRA_ROOT_CA` (the trusted Core CA PEM, not a private key), `ASTRA_FIRMWARE_VERSION` and the board's own enrollment definitions in `arduino_secrets.h`. Power up on Wi-Fi and verify **Devices → Vitals → Signed OTA**. Firebase users must also redeploy `astraPing` to preserve the `ota` capability. Build all subsequent images with the same credentials, transport and installer, and bump the numeric version. Do not share the resulting binaries. Never use a plain sketch or renamed `.bin` as a UNO `.ota`.

**Delivery is board-initiated.** Core devices get offers at the next authenticated check-in. Firebase devices keep reporting directly to Firebase and separately poll `/api/fleet/ota` on the snapshot cadence. This checks the current Firebase enrollment token and returns only OTA offers; it does not duplicate telemetry. Core must be available to deliver updates. No signal after download means installation is unconfirmed. Check the physical device and serial logs before retrying.

**Mixed-version rollout:** In Updates → Recover builds, select ready or staged device-specific builds with different versions and review each device, version and SHA-256 before signing or queuing. Only one release per device may be selected; the server verifies each selected digest and signed release and queues up to 500 devices atomically in one batch. Larger selections create separate batches. Existing signed versions cannot be relabelled. Mixed-version reports record each device target; existing frozen reports are unchanged.

**Pause / Resume:** Admin → Updates offers Pause only while an OTA delivery is Queued, before any ticket has been issued. A paused job remains pending, blocks conflicting updates and Wi-Fi provisioning, and can be resumed or cancelled. Pause cannot recall an offered ticket or interrupt a download or flash. A report may freeze at its deadline with the job still Paused. Deploy all server instances together before using the new state: older instances do not recognize it as pending.

In Admin → Updates → Details, OTA download progress refreshes every 10 seconds while the dialog is open. It shows only the last byte count actually reported by the device; unknown counts are not guessed. Existing UNO V4 firmware reports progress on failure or after verification, not continuously during the download, so the display may remain unavailable and then jump to 100%. A complete download or verification is not proof of installation: Applied requires a target-version check-in.

Keep disabled until **bench tested** with stable power, disconnected pump loads, a recovery cable and the actual board/bootloader combination. No physical update was run by the test suite. USB manifests and signed OTA are different actions.

1. Initially provision each device by USB with its unique private token, its own Wi-Fi credentials, `ASTRA_ENABLE_OTA 1`, the HTTPS server's trusted PEM root `ASTRA_ROOT_CA`, and a version such as `2.0.0-09`. UNO R4 WiFi requires the Renesas core with `OTAUpdate.h` and compatible connectivity firmware. ESP32 needs two OTA application slots. Validate TLS and a test download. Devices that do not report OTA support are rejected.
2. On a **private offline build host**, generate a dedicated Ed25519 signing key, e.g. `umask 077; openssl genpkey -algorithm Ed25519 -out /private/release.pem`. Never transfer that key to Render. Build the new release with the same board ID, token, network settings, OTA configuration and a higher numeric `ASTRA_FIRMWARE_VERSION`. Use a proper Arduino UNO R4 WiFi **.ota** package, not a renamed binary, or an ESP32 application **.bin**, not a merged flash image. The signer does not create board packages. Keep these credential-bearing images private and outside the repository.
3. Example: stage `/private/releases/node01/2.0.1.ota`. Run `python releases.py /private/releases node01 'UNO R4 WiFi' 2.0.1 --key /private/release.pem`. The adjacent `.sig` authenticates board ID, model, target version and SHA-256. Set `ASTRA_OTA_PUBLIC_KEY` on the server to the **public hex value** printed by the signer and choose **one** storage option: the private Supabase bucket below or `ASTRA_OTA_DIR=/var/data/astra-releases` on a persistent disk. Only for manual disk staging, place the image and signature under `/var/data/astra-releases/node01/`. Repeat for each target, keeping the same release key. No private signing key is needed on the device or server.
4. Go to **Updates → Upload OTA** or **Devices → Upload OTA**. Select the exact board, compiled version, package and adjacent 64-byte `.sig` file. This uses an admin-only binary POST to `/api/admin/ota-upload` (allow 8 MiB at the proxy). Private persistent release storage must be writable, outside any served directory. A signed upload is staged, not delivered. Review the digest and target, then type `INSTALL` to queue. For previously staged images use **Devices → Update → Signed OTA**. Use a new version for a changed image. The signature binds the operator-supplied metadata; it does not check whether the compiled firmware actually works or contains the right version. Start with a single spare board. Missing, altered, mixed-model or non-increasing releases are rejected as a batch. UNO waits until the relay is off and the phone is disconnected. A 90-second single-use ticket authorizes one HTTPS download. `Received` for OTA means **download requested**, not flash success. No automatic second flash after download. If a later report still has the old version after 30 minutes the job fails. No contact means the outcome remains unknown. `Applied` requires the target version in an authenticated check-in, not cryptographic proof of boot. Cancellation cannot retract downloaded bytes.
5. The **server** verifies Ed25519 at queue time and before serving. Boards trust the configured HTTPS host. UNO additionally uses the modem's `verify()` and ESP32 checks SHA-256 and ESP-IDF image validation before selecting the inactive partition. This is not a substitute for hardware secure boot. Verify recovery from a failed upgrade on the bench; use USB if the device stops reporting. If TLS, secure storage, proxy log redaction or hardware verification are unavailable, leave OTA disabled.

### Render startup and port binding

The backend binds the configured `PORT` before recovering the local session and synchronizing the fleet. During recovery, `/api/status` returns HTTP 200 with `status: STARTING`, while state-changing and fleet endpoints return 503 until the initial recovery attempt finishes. Afterward it reports `ONLINE`; a failed Firebase sync can still leave the fleet using cached data, so inspect the sync status in Admin. Startup progress is printed with `[ASTRA]` markers. If recovery is stuck, check the last marker and Firebase/storage connectivity; a bound port is not proof that fleet recovery completed.

ML models load on first use by default instead of delaying server startup. `ASTRA_PRELOAD_MODELS=1` enables optional background warm-up; if model files are missing, training can be CPU-intensive and the first optimization request can take a long time. The recommended validated launcher remains `python run_production.py`; it checks storage and credentials before the server starts. Do not bypass its checks merely to force a deployment.

### Version compatibility for ASTRA-UR4-003

For this board only, an operator-confirmed installed V3 reports the literal `3`. The server compares that exact report as `3.0.0` for OTA eligibility. All signed targets must still use `major.minor.patch`, and other devices or abbreviated reports remain rejected. This exception is based on the owner's confirmation; it is not cryptographic version attestation. Remove or reassess it if the board is replaced or runs another build reporting `3`. It does not change release-signature checks, one-offer behavior, or repair an unconfirmed transfer.

### UNO R4 WiFi V3.0.2 candidate

The candidate retains V3 OTA behavior but passes `formatOnFail=0` when initializing bridge OTA storage. If SPIFFS cannot mount, OTA fails instead of requesting a format. It still writes and removes its reserved `/u` file during an update, and it does not patch the ESP32 bridge failed-download crash defect. A root certificate must verify the current Core server; updating the local header does not update the board until the RA4 sketch is installed. A later OTA image must be rebuilt with the same corrected root and a new compiled version. Compile and mock tests do not prove field installation or future Cloud provisioning.

### UNO R4 WiFi V3.0.0

V3 retains the 2.0.13 OTA preflight ordering and connectivity recovery. The starter sketch, generated header and setup page all use `3.0.0` by default. Always verify the actual value in the private header, which overrides the sketch default. This is an application version, not connectivity-module firmware. A successful compile or simulated OTA test does not establish a successful physical OTA install. Do not automatically repeat failed offers; on Render Free, update jobs remain in ephemeral SQLite unless durable fleet storage is configured, so deploys may erase history.

### UNO R4 WiFi 2.0.13 — prioritize a received OTA offer

After receiving an OTA offer the sketch now starts preflight before independent Firebase archive or decision calls, which could otherwise consume the 90-second download grant. An unsent archive snapshot is retried later with fresh data. This fixes a possible expiry path, not proof of the cause of any particular unconfirmed offer; a reboot, TLS or network failure can still prevent a download. Install the updated sketch by USB using the existing private header, and update its `ASTRA_FIRMWARE_VERSION` to `2.0.13` (or a higher unused version). Once that running version is confirmed, the next supervised OTA target must be higher still; do not try to install an older 2.0.8 image. Never repeat automatically or weaken signing checks.

### UNO R4 WiFi 2.0.12 — supervised OTA check

Deploy Core/Admin **before** using this sketch: version 2.0.8 uses the short `/r/` download route, which must not be logged by the proxy. Arduino WiFiS3 formats commands in a 128-byte buffer. The legacy URL exceeded it; 2.0.8 refuses a host that would still overflow (`OTA_URL_TOO_LONG`). Version 2.0.10 sends the configured trusted CA including its NUL terminator to the bridge and prints OTA stage markers before modem operations. This is a workaround for bridge certificate string handling, not a confirmed fix for hardware resets. 2.0.12 schedules a best-effort failure report on the next idle loop and recovers failed pre-POST destinations after rejoining, with bounded backoff. New jobs include the server-verified package size. An older offer without it is refused (`OTA_SIZE_INVALID`); create a new approval after deployment rather than relying on an old pending job. The Firebase command poll uses the same backend. For direct Firebase Function pings, also deploy `firebase_ping` to retain the new connectivity firmware field in Vitals. Core check-ins and the separate `/readings` archive do not need a Function deployment.

1. With the pump isolated and power stable, check the **connectivity module** in Arduino IDE → Tools → Firmware Updater. [Arduino's nonblocking example](https://github.com/arduino/ArduinoCore-renesas/blob/main/libraries/OTAUpdate/examples/OTANonBlocking/OTANonBlocking.ino) requires 0.5.0 or later. Use an up-to-date Arduino Renesas UNO Boards package. If updating the bridge, follow Arduino's USB instructions and restore the sketch afterwards. Do not interrupt a flash.
2. Install the 2.0.12 starter over USB. Keep the private header and set the application version to `2.0.12`. Check **Devices → Vitals** for the app version, connectivity firmware and verified check-in. `99.99.99` is a WiFiS3 read failure, not a real version. Unknown or unsupported versions prevent downloading.
3. For a supervised test, compile a fresh `2.0.13` application and sign its `.ota` with matching metadata. Release the BLE connection, confirm relay off and authorize once. The sketch attempts the normal archive upload before starting OTA. No live progress uploads compete with the modem. Watch `[OTA] bytes` on Serial or **Updates → Details** for the last reported phase, bytes and elapsed time from preflight. The verified receipt is best effort, sent before install; a failure is reported on the next successful check-in/poll. Neither is proof of boot. Only a subsequent matching firmware version confirms **Applied**.
4. DNS, startup, byte count and package verification are separate checks. UNO code `-26` is a modem command failure, not a specific diagnosis. A 30 s stall or 120 s total download budget prevents installation, even if the next byte count is complete. These are sketch deadlines checked between calls, not hardware interrupts: modem commands including `startDownload()` can block. The sketch services local control and BLE between polls and refuses installation if either the relay or a BLE connection becomes active during transfer.
5. There is no safe per-transfer abort in this bridge API. On timeout the sketch stops polling and will not install; this does not guarantee the bridge stopped its background task. Once a transfer has been attempted, the sketch rejects another in the same boot. After a failure, confirm no flash is underway, restart under supervision and inspect the cause before issuing a new approval. Have a USB fallback. No automatic rollback or unattended recovery from power loss during flashing is guaranteed.


### One OTA offer and explicit reattempt

An authenticated idle device can receive another short-lived ticket for the same authorized OTA job if an offer response is lost. Unexpired tickets remain valid until the first download claims the job; a claimed download is not reoffered. If no download is confirmed within the 24-hour offer window, the next Admin refresh or device poll marks the job **Failed · OTA_OFFER_UNCONFIRMED**. This means no confirmed download request, not a proven modem or download failure. If a matching device failure arrives later, it replaces this generic diagnosis. An authorized download is **Received**, not proof of transfer or installation; it is never automatically reoffered.

For a failed job, **Updates → Reattempt** verifies the stored image and creates a new, separately authorized job after `INSTALL` confirmation. Inspect the board, confirm no flash or old transfer is running, verify its actual firmware and keep USB recovery ready first. Received/in-progress jobs cannot be reattempted. Offer failures may be reported by Core without device contact; detailed error stages require a successful authenticated device report and may be lost on reset. Deploy this Core/Admin change before relying on it; older deployed servers will keep reoffering.

### Remote OTA failure details (UNO 2.0.4 and later)

Deploy Core and Admin together. For device stages, use the updated sketch, not just a renamed package. On a board with unreliable OTA, install by USB with the pump isolated and power stable. Keep the private header and set `ASTRA_FIRMWARE_VERSION` to an unused higher version. After confirming the new verified check-in, increment the version again for a supervised OTA test, export a **fresh** application binary, package and sign it with matching metadata. No key rotation or Firebase Function change is required.

Open **Updates → Details** or search the audit log for **OTA diagnostic**. Server findings can appear while Offered, even with older firmware. A successful fetch clears the active warning, not the audit event. `Received` means the server authorized the response, not that every byte arrived. A device failure appears on its next successful authenticated check-in or command poll; 2.0.12 schedules it immediately when idle. Older firmware normally waits five minutes. Device results are held in RAM; a reset before reporting can lose them. No check-in means no new board evidence.

- `OTA_INIT_FAILED`, `OTA_CA_FAILED`, `OTA_DOWNLOAD_FAILED`, `OTA_VERIFY_FAILED`, `OTA_INSTALL_FAILED`: board stage and library result when available. A download error alone cannot distinguish TLS, network and server failures. `OTA_NOT_IDLE` means the UNO stopped before installation because of BLE or relay activity. `OTA_DEVICE_FAILED` is a legacy or unrecognized failure; old jobs cannot be diagnosed retrospectively.
- `OTA_TICKET_EXPIRED`: a recognized ticket arrived outside its 90-second window. Unknown, superseded or consumed tickets cannot be attributed. `OTA_STORAGE_FAILED` means Core could not read the release; `OTA_VERIFY_FAILED` from Server means verification or digest comparison failed. Server evidence takes precedence over a generic failure acknowledgement. `OTA_VERSION_MISMATCH` means the reported version prevented the upgrade or a report at least 30 minutes after download authorization still did not match.

Uploads and INSTALL check the final package SHA-256 per device against staged history and OTA jobs. Same-version re-signing remains supported. Disk mode checks sibling packages. Supabase reserves `digests/<device>/<sha256>` with the version before publishing; interrupted uploads can be repeated with the same version. The reservation survives SQLite loss. Older bucket objects without retained history are not automatically indexed until re-staged or queued. Do not re-use known duplicate legacy releases. Different hashes do not prove the compiled version is correct.

### Offline OTA Studio (no CLI required)

Download `ASTRA-OTA-Studio.zip` from the repository root, extract `ASTRA-OTA-Studio.html` and open the local file in current Chrome or Edge. The ZIP contains only that standalone HTML. Generate an Ed25519 key once and save the unencrypted private PEM outside the checkout, or import the existing PKCS#8 key. Copy the public hex into Render's `ASTRA_OTA_PUBLIC_KEY`. The optional `public-key.sig` is a self-signature over the 32 raw public bytes, not a trust anchor, Render setting or release signature.

Select a **UNO R4 WiFi** sketch application `.bin` exported without bootloader (Renesas flash origin 0x4000; up to 240 KiB). Studio checks the initial vectors, compresses with LZSS, constructs the [Arduino UNOR4WIFI header](https://github.com/arduino-libraries/ArduinoIoTCloud/blob/master/extras/tools/bin2ota.py), checks CRC32 and round-trips the payload. An existing compatible `.ota` can also be signed. ESP32 application binaries stay `.bin`. These checks do not inspect embedded identity or prove compatibility. Set the exact enrolled ID, board and compiled version, sign, and save **both** the image and `<device>-<version>-<digest-prefix>-<key-id>.ota.sig` (ESP32: `.bin.sig`). Upload the pair per step 4. A different image, ID, model or version requires a new signature. Reuse the same key for later releases, not a new key per device.

**Signature mismatch:** In Studio select the final image as uploaded, enter the same ID, board and version, and use **Check an existing signature** with the 64-hex Render public key and firmware signature. No PEM is needed to verify. Compare the displayed key ID with the Admin upload dialog; this short fingerprint is not itself a Render setting. To sign again import the original matching PEM. Generating a new pair will not match the deployed key unless you also deploy the new public key. After a deliberate rotation, re-sign and upload the **identical** staged firmware with the active key. Supabase keeps the original package immutable and adds a detached `.sig.<key-id>` object; disk storage atomically replaces only the signature. The current key is always required for delivery. Changed firmware requires a new compiled version.

### Private Supabase OTA storage (no Render disk for firmware)

1. In the same Supabase project used by ASTRA accounts, open Storage and create a **private** bucket `astra-ota`. Do not add client policies granting access to this bucket. Check for existing broad `storage.objects` policies: firmware can contain device credentials. If restricting content, allow `application/octet-stream` and at least 8 MiB plus 64 bytes per object.
2. In the backend service environment set `ASTRA_OTA_BUCKET=astra-ota`, **unset** `ASTRA_OTA_DIR`, retain the server-only `SUPABASE_SERVICE_ROLE_KEY` and set `ASTRA_OTA_PUBLIC_KEY` as above. Deploy the updated backend. Do not put the signing private key on Render, in Storage or in the client.
3. Use Admin's upload form, **not** the Supabase dashboard. ASTRA checks bucket privacy, then creates one object containing the detached signature followed by the image. Never flash this stored object directly. ASTRA rechecks the signature and strips it before device delivery. Re-uploading the same release is safe; a changed image requires a new version. Monitor storage and egress quotas; uploading, queueing and delivery can each consume quota.

Only release files and digest reservations move to Supabase. If Render clears SQLite, pending jobs, tickets, and deployment history can be lost. Verify the board's actual installed version before re-queueing an already staged release. The full `run_production.py` launcher still requires a persistent SQLite volume; configuring a bucket does not replace that requirement. Render must be reachable for board authentication and downloads.

## Opening the console

Offline demo files and the uploaded reference sketch are intentionally excluded from the production release.

For real use serve `run_production.py` behind HTTPS and open `/admin`. Do not expose the application directory or database through a static web server. Set environment variables before starting the backend:

- `ASTRA_ADMIN_SECRET`: a unique, high-entropy operator secret. Admin sessions are server-local; do not use a farmer password or Supabase key here.
- `SUPABASE_SERVICE_ROLE_KEY`: server-only key for the configured ASTRA Supabase project. Required for the account directory, workflow import and authenticated farmer app features. Never include it in HTML or firmware.
- `ASTRA_FLEET_DB`: absolute path to a private SQLite file on a **persistent writable volume**. The default file next to the backend is for local use. Provision its parent directory first. Back up the database using SQLite backup tooling. A redeploy on an ephemeral filesystem can lose enrollment and history. Use a single server instance; this is not replicated storage.

## Bringing existing installations online

1. In **Farms → Import workflows**, create missing primary farms from `soilsense_workflows`. Import only reads user ID, installation label, district, crop and area. A workflow represents one primary farm, not proof of a device connection. Register additional farms manually. Signed-in Core UI users sync their primary farm metadata to the same server.
2. In **Devices → Enroll device**, choose the farm, board type and a unique permanent ID. Store the displayed definitions in that board's local `arduino_secrets.h`. The database stores a hash, not a recoverable credential. If lost, revoke and use a fresh ID. Do not publish credentials or distribute a compiled binary containing another device's credentials.
3. Configure the sketch's Wi-Fi and backend hostname. For UNO R4 use the production BLE sketch with Wi-Fi logging enabled. For ESP32 also set `ASTRA_BACKEND_HOST` and the trusted PEM root as in `astra_node/arduino_secrets.h.example`. Set `ASTRA_FIRMWARE_VERSION` to the actual release being built. Compile and flash each board locally. Confirm a check-in before rollout. Unprovisioned boards keep their legacy paths; they are not silently assigned to an account.
4. Refresh **Devices** to see server-received status. Boards aim for five-minute check-ins; online means the last one arrived within 12 minutes. Offline is not proof of power loss. **Vitals → Recent check-ins** retains up to 288 samples per device. CSV timestamps are Unix seconds. Sensor flags distinguish fallback values. Battery is shown only if reported. De-enrollment rejects future authenticated fleet traffic and cancels pending jobs. It does not shut off local operation, disable legacy endpoints or erase stored history. Account deletion is separate from device revocation.

## Delivery and support

- Select one or up to 500 eligible devices. Diagnostics changes reporting only: UNO extended reports buffer occupancy, ESP32 extended reports free heap. Non-OTA pending deliveries may be retried on check-in. OTA is offered once per authorized delivery, even after a reset. `Offered` means the server returned a job, `Received` for USB manifests means the device acknowledged its ID, `Applied` requires a matching reported version or acknowledged diagnostics setting. These are device reports, not cryptographic firmware attestation.
- The **Firmware · USB manifest** option is a release notice, not OTA flashing. Supply one board family per batch, HTTPS release URL, version and SHA-256. Use a release artifact without private device credentials. A technician must validate release provenance and checksum, retain the board's own credentials, and install over USB. Withdrawing a manifest cannot recall copies already received.
- **Advisories** records the signed-in Core dashboard's displayed field decisions as a group. Identical consecutive reports within 24 hours are deduplicated. Actions are user reports, not verified physical operations. **Support** sends replies and guidance to the signed-in user's Help & support inbox. These require network access and a valid Supabase session. They do not backfill previous unrecorded decisions or messages.
- Legacy single-session tools remain under **More**. Their shared telemetry is not used for fleet counts. The fleet audit view shows the most recent 500 events. Health and counts are snapshots; refresh to check new reports.

Run `python -m unittest test_fleet` for offline lifecycle tests. Run `python -m unittest test_admin test_fleet test_live` with the backend dependencies installed. Live Supabase, certificates, serial output and both board builds require separate staging verification before deployment.

## Node 09 telemetry

To report live data, flash `astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino` with private enrollment definitions as above. This is based on the supplied 09 sketch, including dry/wet ADC 16288/7680 and the quiet Firebase serial logger. The original unmodified sketch only posts to the shared legacy endpoint and cannot identify an enrolled node. Default managed version: `2.0.0-09`. The extended diagnostic setting includes the buffer count. **Telemetry** filters the fleet by last reported mode, relay, missing profiles and fallback flags. Online status is based solely on server check-in age. An offline node's displayed state is historical. The 1.5-second BLE interval is local; Wi-Fi snapshots are scheduled every 5 minutes. A profile ID is the numeric ID stored on the board, not a guarantee that the crop still matches the farm record. The conductivity calculation uses an experimental factor in 09.ino, so verify raw EC measurements before acting on it.

## Research and storage acceptance checks

Open **Research** beside Overview (or `/admin#research`). The trend averages valid authenticated samples across all active enrollments or one farm for 1, 6 or 24 hours. Reports, not farms, are equally weighted. Gaps mean no valid data. The connectivity pie tracks last contact; bars average latest valid readings from online nodes per farm. Select a farm bar, then a node ID to open **Telemetry**. CSV on Research exports latest reports, not historical bins. Refresh runs every minute while the live view is active; nominal UNO reporting interval is five minutes. The 12-minute online window is not continuous BLE streaming.

**More → Core connections** tests cloud reads only. Use staging with synthetic data before rollout:

1. Sign in to Core as a test farmer, save a workflow, check `soilsense_workflows.updated_at` and reload with the same login on another browser. Confirm a second user cannot read or change the first user's row. A service-role read does not test farmer RLS.
2. Enroll a test board and verify its new readings in Research. Submit a support request, restart the service and confirm the samples and thread remain. These records live in the private fleet SQLite database on the persistent volume, not in Supabase or Firebase. Back up the database before upgrading; ticket tables and a sample index are added on initialization.
3. Firebase is a separate archive. The inherited UNO direct HTTPS posts to `readings` and `decisions` do not include Firebase credentials. Restrictive rules can reject them even when the admin reader works. Keep rules private; use an authenticated writer or trusted server integration before relying on this archive. Verify a successful write and read back the matching new record in staging. Never grant public write access or put a service account on a board.

## Help & support and password recovery

Open the Core account menu → **Help & support**, also accessible during setup. Farmers can link their own farm/device, reply, and mark notifications read. Foreground inbox polling runs about once per minute; optional Web Push requires the configuration below and explicit user permission. Super Admin → **Support** lists tickets and status history. Farmer replies reopen unresolved or resolved threads; closed threads are read-only. Deletion, replacement and de-enrollment tickets are requests only. Independently verify identity before taking separate action. Never request passwords, recovery links or device credentials.

Set Supabase Auth Site URL and allowlisted redirect to the exact production HTTPS Core root (e.g. `https://astra-1-uf7q.onrender.com/`), not `/admin`. Configure SMTP and the standard recovery template using `{{ .ConfirmationURL }}`. The browser handles the implicit `type=recovery` fragment; a custom PKCE/code template is not interchangeable. Test **Forgot password?** and the administrator email action with a staging mailbox, including expired links. On Android the email can open the HTTPS site in the system browser; return to the app to sign in after resetting. Confirm no recovery links are captured by analytics or logs.

## Remove a farm or change the primary location

- **Super Admin → Farms → Remove farm**: verify the owner, ID and device count, then type the farm name. This archives the complete farm, removes its devices, jobs and advisories from active views, revokes board credentials and cancels pending jobs. It cannot recall a downloaded release or switch off equipment. Verify site safety separately. There is no portal undo. The farmer login, workflow, support threads, audit entries and historical samples are not erased. Other farms are unaffected.
- Removed primary farms are excluded from workflow import and member sync. With Firebase fleet enabled, removal writes a marker under `fleet_v1/nodes/removed_<farm-id>` together with credential revocations, so even a rebuilt cache excludes the farm. If Firebase sync fails, reconcile the fleet before retrying. Back up the registry before changes.
- **Core → Dashboard → Edit location**, or **Account → Edit location**: select the state/UT and district and save. This updates the current user's primary workflow and refreshes local weather and market information without resetting the crop or restarting analysis. The existing workflow sync saves the location to Supabase when connected. It does not relocate other farms or restore an archived farm.

### OTA Studio inside Admin

Open **Updates → OTA Studio** to package and sign a compiled UNO `.bin` or
existing `.ota` in the browser, then select **Upload to Admin**. The private
signing key remains in the sandboxed browser frame; the server receives only
the signed image and signature. Upload verifies and stages the release; a
separate `INSTALL` confirmation is still required before a board can install.
The device ID, board and compiled version must match the actual image. This
studio does not compile `.ino`, `.h`, or project ZIP files. Arduino IDE or an
independently secured build environment is still needed for compilation.


### Integrated Admin OTA preparation

In **Devices → Push update**, choose **Signed OTA → Prepare from firmware**,
or use **Updates → Prepare OTA**. For UNO select the exported application BIN
without bootloader (or an existing OTA), the board and the exact compiled version.
Admin packages, signs and stages in the browser, then requires a separate INSTALL
confirmation. First import the Ed25519 PKCS#8 PEM matching the deployed public key.
It is saved as a non-extractable browser key for this browser and origin, not on
Render. Clearing browser data loses it; keep a secure backup. Any script executing
in the Admin origin may use the key. Use **Forget saved key** to remove it.

For a selected batch, **Prepare device-specific batch** accepts one file per UNO,
named with the exact device ID (`DEVICE-ID.bin` or `DEVICE-ID.ota`), all compiled
at the same target version. It checks that each image contains its ID and signs
and stages them individually, then offers an explicit batch INSTALL confirmation.
The ID-string check is only a mistake detector: it cannot prove which token or
version is embedded, or establish firmware authenticity. Confirm each build's
credentials; never use one board's image on another. Earlier stages remain if
an upload fails, and a failed response can leave the last stage's outcome unknown;
no jobs are queued until confirmation. Common-image rollout requires a separate
identity migration and is not supported by these device-specific builds.

**Restore known-good** is a roll-forward, not a downgrade: rebuild the known-good
source at a version newer than each selected board's running version, using each
board's own credentials; stage those builds, then confirm installation. Existing
anti-rollback and signature checks remain in force. No automatic device-side
rollback is assumed if a board fails to boot. Test the restore before deployment.

### OTA batch report and issue messages

For new OTA jobs, the Admin review offers a report deadline (one hour to seven
days; default 24 hours). A frozen report becomes available when all jobs in that
batch reach Applied, Failed or Cancelled, or at the deadline, whichever comes
first. Offline or otherwise pending jobs remain pending, not failed. In Update
history, use **Report** on an OTA job and **Download PDF**. It includes a
before/after graph based on authenticated check-ins within 12 minutes, per-device
firmware, selected reported vitals, delivery state and recorded errors. If a long
transaction overlaps the deadline the snapshot is marked `deadline-delayed`, not
misrepresented as an exact deadline observation. A background scanner checks
for due reports roughly every five seconds while the server is running; writes
also finalize reports. It cannot run when Render sleeps or loses the database,
and is not a durable scheduler. Old batches are not retroactively tracked. Separate 500-device transactions have separate reports.

At report completion the server automatically creates one priority in-app support
message per affected account for devices marked Failed. Admin can also type
**SEND** to retry missing notices. This is idempotent per
batch/account and skips retired or reassigned devices. These messages describe
the frozen report; a later device state can differ. Opted-in browser subscriptions
also receive a queued generic Web Push alert when configured. Queueing is not
proof of delivery. The worker retries transient failures and removes expired
subscriptions; delivery is at least once and can duplicate after a crash.

Reports and messages use the existing fleet SQLite database, not Supabase
transactional storage. On Render Free they can be lost on restart or redeploy;
the PDF is not reliably available forever. Do not rely on this for production
history until durable job and report storage is implemented and verified.

### Initial Wi-Fi credential sync (test implementation)

`ASTRA_CREDENTIAL_VAULT_KEY` can configure an AES-256 key for the device-only
`/api/fleet/credentials` endpoint. Active Core and Firebase-channel UNO enrollments can sync, authenticated
with their existing device token against the appropriate registry. Revisions reject stale or
conflicting retries; Wi-Fi credentials and the original token are encrypted in
the fleet database. Wi-Fi credentials are not returned to Admin; an authenticated Admin may explicitly reveal an available device token after accepting a security disclaimer. Successful reveals are audited without recording the token. Revoking a device removes its
encrypted records. If a key is changed without migration, existing records cannot
be decrypted. The database is still **ephemeral on Render Free**: neither its
records nor the revision counter are guaranteed to survive a restart. Never use
a live farmer's credentials to test this.

The UNO sketch has an opt-in `ASTRA_ENABLE_CREDENTIAL_SYNC=1` path which sends
only the initial header credentials as revision 1 after a successful connection,
when idle and with no pending OTA. It checks the server acknowledgement and
retries later. It is not yet hardware-tested and does not implement BLE Wi-Fi
updates, persistent revision tracking, automatic build jobs. Do not flash it as a finished provisioning solution.

### Experimental server-side sketch builds

Admin > Devices > Push update > Signed OTA > **Build from sketch** accepts the
checked-in UNO `.ino` only when its SHA-256 matches the server-approved copy.
Select a version to validate each selected device. The review lists farm, account,
header errors and a masked `.h` summary, with individual approvals and an
approve-all-valid shortcut. The signing key is checked only after review. The
reviewed Wi-Fi revision, check-in host, certificate fingerprint and source digest
are rechecked before each build; a mismatch requires a fresh review. A certificate
fingerprint identifies a certificate but does not establish trust in the server.
The in-process worker reads
the device's encrypted Wi-Fi settings and token, preserves its Core or Firebase
ping channel, builds a separate UNO BIN, packages it, and exposes only its
digest to the browser. The existing browser key signs each digest; the server
verifies each signature and stages the corresponding private image. A separate
`INSTALL` confirmation queues delivery. The image contains plaintext device
secrets even though Admin never sees them in the header preview.

This is an **experimental test implementation**, not an isolated hosted
worker: it requires `ASTRA_MANAGED_BUILDER=1`, `ASTRA_OTA_CA_PEM` containing a
valid OTA trust certificate, an installed Arduino CLI with UNO core and required
libraries, the vault key and signed OTA storage. It executes one build at a time
in a server subprocess, and temporary files/build caches can contain secrets.
Jobs are in process memory, disappear on restart, expire after 30 minutes and
require the Admin browser to remain open. Render Free is not a reliable build
worker or durable database. A configurable separate sandbox and persistent job
queue are still required for fleet use.

If Wi-Fi revision changes during a build, before queuing, or before download,
that generated release is rejected; it cannot recall an image already
downloaded. Existing firmware cannot yet change Wi-Fi via BLE or keep a durable
credential revision, and has not been tested with this flow on a real board.
Use synthetic credentials only for experimental builds.

### Optional isolated compiler container

The managed builder can opt into a per-build Docker sandbox by setting
`ASTRA_MANAGED_BUILDER_MODE=container` and `ASTRA_WORKER_IMAGE` to a reviewed
local immutable image ID. See `tools/uno-build-worker/README.md` for context and
image construction. Builds run non-root, without network, with a read-only root,
tmpfs, resource limits and no capabilities; no backend cloud keys are passed to
the container. The backend and Docker daemon remain trusted, and Docker is not a
VM. This is still a local, sequential, ephemeral job flow requiring the browser;
it is **not** a separately hosted scalable queue, and is not automatically
available on Render Free. It accepts only the approved checked-in sketch. A
separate INSTALL and browser signature remain required.

### Experimental PostgreSQL fleet image (not enabled automatically)

`supabase_fleet_image.sql` installs a private, RLS-enabled single-row image
store. The app can opt into it with `ASTRA_FLEET_POSTGRES_URL`, a **server-only**
PostgreSQL connection string; TLS hostname/certificate verification is required.
No key or connection string belongs in a browser, repository or chat. The DB
role must have access to `astra_private.fleet_image` (API roles are deliberately
revoked). Keep `ASTRA_CREDENTIAL_VAULT_KEY` stable and backed up independently.

This experimental implementation serializes the existing SQLite database into a
PostgreSQL row and locks it for each transaction. Jobs, single-use grants,
reports, encrypted credential records and history commit together, without an
asynchronous backup window. It fails closed if the DB or initialized row is
unavailable. **All requests serialize on one row, with a 64 MiB image limit.**
It has not been load-tested for 1,000 boards; it is not a native-table design or
a production scalability claim. PostgreSQL access and operator backups remain
sensitive because the image contains account data, tokens/hashes, and metadata.

To cut over: stop **all** old fleet writers, take and verify a backup including
SQLite WAL, apply the migration, configure the DB URL and vault key privately,
then explicitly import the offline DB with
`python init_postgres_fleet.py --import-sqlite /path/to/fleet.sqlite --confirm STOPPED-ALL-OLD-WRITERS`.
For a genuinely new fleet only, use `--empty --confirm CREATE-EMPTY-NEW-FLEET` instead. Never use empty initialization to migrate an existing fleet.
Initialization refuses to replace an existing image. Do not start old SQLite
writers afterward or allow multiple independently initialized stores. Validate
using synthetic boards and test outage/recovery before any real rollout. This
migration does not deploy the app or perform a cutover.

### Optional priority Web Push

Configure `ASTRA_PUSH_VAPID_PRIVATE_KEY` as an unencrypted PEM-encoded P-256
private key and `ASTRA_PUSH_VAPID_SUBJECT` as a `mailto:` contact or HTTPS URL
in the server environment. Persist and protect the key: changing it requires
users to disable and re-enable subscriptions. Farmers opt in or out under
**Help & support → Priority alerts** in an HTTPS browser with Push and service
worker support; device/OS browser behavior varies. No secrets or device IDs
appear in push payloads. Push endpoints are restricted to supported Google,
Mozilla and Apple services; redirects are forbidden. The user must be signed in
when registering or removing a subscription. Web Push is not native Android
FCM; WebView/iOS availability must be tested on each target device.

The push outbox shares the fleet store, so it is lost with ephemeral SQLite.
It only sends while the server is awake and configured; with a durable store it
retries later. Admin sees queued counts, not proof of delivery. A crash between
sending and recording success can produce a duplicate. This has automated tests
with synthetic subscriptions and encrypted messages, not real-device delivery.

### Wi-Fi provisioning: integrated test candidate, disabled by default

Core's Help page now has a Wi-Fi form. For a board built with
`ASTRA_ENABLE_WIFI_PROVISIONING=1` and credential sync enabled, Core reads a
board-generated challenge and revision over BLE, authenticates the signed-in
owner to the backend over HTTPS, and sends an AES-GCM encrypted, challenge- and
revision-bound packet in acknowledged BLE chunks. The backend uses the stored
device token to create the packet but does **not** store the new Wi-Fi settings
until the board later posts its authenticated credential sync. Passwords are not
returned to Admin, included in telemetry, or intentionally logged. The farmer's
phone needs internet for authorization; the board need not be online. The board
stores two CRC-checked, revisioned records in distinct UNO data-flash blocks,
keeps the previous valid record on an interrupted write, and uses the newest
valid record instead of compiled Wi-Fi settings. After Bluetooth disconnects
and the relay is idle it reconnects, then retries credential sync after check-in.

**Do not enable this candidate for a rollout yet.** Automated host tests cannot
prove the board's hardware RNG, BLE MTU/timing, data-flash write behavior,
power-loss recovery or data-flash survival across the installed OTA bootloader.
The server latches a conservative compatibility requirement when it issues a
Wi-Fi packet and rejects images without the Wi-Fi-store format marker; it also
refuses to issue a packet while an OTA is pending. The marker is not a code
attestation and does not prove that OTA preserves flash. Managed builds now enable the flag and require the Arduino Crypto 0.4.0 library in the worker image.
A successful synthetic compile or simulated torn write is not hardware proof.
Core reports a missing provisioning characteristic on older firmware. Use only
synthetic credentials and do not full-flash or deploy based on this candidate.

For candidate firmware compilation, install the Arduino `Crypto` library version
0.4.0 in addition to the existing sketch libraries. The Wi-Fi settings popup is
on **Device Connection & Health**, and also in **Initial Setup**. It is a test
candidate, not evidence that an existing board supports provisioning.

### Bulk firmware popup

Admin → Devices or Updates → **Bulk firmware update** opens a single sketch
selection with rows for enrolled UNO boards, farm/location, account, per-device
`.h` validation and individual or batch selection. **Create Prelim Header**
uses the latest snapshot to show masked, non-compilable per-device summaries,
even when the builder is unavailable. It does not decrypt credentials or check
the sketch/certificate; final server validation remains required. Header summaries
mask Wi-Fi and tokens; the actual header is built privately by the worker. A matching
prebuilt BIN for each board can use the separate BIN action. Approving headers
stages signed images; the separate `INSTALL` confirmation authorizes the queue.
Currently the sketch must exactly match the server-approved source. The optional
durable queue can submit all approved devices atomically to separately hosted
workers; an optional configured worker signs and stages them, or the browser can sign in manual mode. Pending and staged builds can be recovered later.
The local runner remains sequential and process-local. Neither mode deploys or
configures a hosted worker automatically.

With `ASTRA_CREDENTIAL_VAULT_KEY` configured at enrollment, new UNO device
tokens are encrypted into the vault immediately, before Wi-Fi sync. Existing
boards can supply their original token on an authenticated Core check-in or
Firebase OTA poll; the server encrypts it into the vault when absent. The one-way
enrollment hash cannot be reversed, and this does not recover Wi-Fi credentials. Missing keys or missing board sync appear as per-row errors. In Admin → Devices, **View token** requires disclaimer confirmation, checks the active enrollment, and hides the token after 30 seconds or when the dialog closes. The token is sent to the authenticated browser; use a private screen and trusted device. Hash-only tokens cannot be recovered.

### Firebase research streams in Admin

The production UNO sketch sends sensor samples to `/readings`, autonomy and
backend/Wi-Fi decisions to `/decisions`, and profile/autonomy messages to
`/serial_log` in the configured research RTDB. Core UI also writes watering
engine, override and farmer-prompt events to `/decisions`. The separate private
`/fleet_v1` registry is synchronized by the Firebase fleet bridge; it is not
exposed as raw database records in Admin.

Admin → Advisories shows the authenticated crop-advisory records and, separately,
a paged Firebase decision history. Decisions can be unattributed, contain a
hard-coded legacy node ID, or come from unauthenticated archives; do not treat
them as proof of a device identity, farm, user response, or successful action.
Admin → Core connections → Research archive also provides readings, decisions
and profile/autonomy log streams. Serial messages are limited to known safe
firmware formats; other text is hidden. The Firebase archive reader requires
read access using `ASTRA_FIREBASE_ARCHIVE_CREDENTIALS` when the archive is in
another project. This is a read-only view of the existing Firebase data, not an
import into the native fleet, and it does not recreate missing historical crop
advisories or responses. All archive endpoints require an Admin session.

### Compatible sketch upload (durable builder)

The durable build flow accepts a single UTF-8 `.ino` up to 512 KiB. The
administrator-selected bytes are encrypted in the private build database and
bound to each job by SHA-256. The worker uses the image's fixed support headers
and installed libraries; it does not accept additional source files or install
libraries. The sketch must implement the ASTRA firmware interfaces and can read
the generated private header. A successful compile or automatic signature does
not prove that OTA, BLE, credential synchronization or hardware behavior works.

Deploy the additive `uno_build_sources`/`source_ref` migration in
`supabase_build_queue.sql`, rebuild and restart the worker image from the deployed
commit, and set its new immutable ID as `ASTRA_APPROVED_WORKER_IMAGE` on Render.
The worker and web process must share the credential vault key. Each build still
requires per-device header review and a separate typed INSTALL to queue an OTA.

### Research and crop-planning model controls

The existing Research dashboard is unchanged. Its workbench examines authenticated fleet snapshots (at most 288 retained per device and at most 5,000 per query), while the Firebase decision page is unverified and page-limited. The local CSV analyzer runs in the browser, does not upload or retain observations, and does not verify their source. Synthetic model-training datasets are labelled separately; they are not measured yield or market history.

ML models → Crop settings & model replacement edits crop-planning baselines and can replace the planner's yield and/or price predictor with non-executable JSON. Applying requires `APPLY`, provenance and a matching revision. A `linear_v1` yield model has `intercept` and all five coefficients `n_gap`, `p_gap`, `k_gap`, `max_temp`, `rain_vol`; `constant_v1` price has a `value`. These are simple alternatives, not imported RandomForest/ARIMA models, and are not automatically trained or validated. Arbitrary pickle uploads are not supported. Review data, units and model performance before making agricultural decisions. Blank model fields restore the existing predictors; Load default baselines restores baseline values. Changes affect Core crop planning only, not the UNO firmware, watering engine, or other crop databases. Editing baseline parameters does not retrain existing synthetic models.

Settings are stored in the fleet database, not Firebase device backup. On Render a PostgreSQL fleet database or mounted persistent fleet volume is required before saving. For an **existing** experimental native PostgreSQL fleet schema, apply `native_planning_controls_migration.sql` as the schema owner and then set `ASTRA_ENABLE_PLANNING_CONTROLS=1`; without it, existing crop planning stays on defaults and the editor is disabled. Back up the database and verify permissions and persistence before enabling. This migration is not applied automatically to a live database.


### OTA retry batch and Wi-Fi changes

Reattempting a failed delivery creates a new job in the original batch. Reports already frozen remain unchanged; before freezing, the report records the most recent attempt per device. Update history retains all attempts. If Wi-Fi changed since a managed build was staged, Admin asks whether to proceed with that older image: it may contain stale network defaults and could make the device unreachable. Approval is specific to the current Wi-Fi revision and is audited. A further change before offer or download blocks the delivery again; signatures, identity, trust pins and anti-rollback remain enforced. Stage-time checks are unchanged. Deploy all server instances together before using revision overrides.
