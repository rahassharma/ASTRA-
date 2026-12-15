# Firebase device check-ins (optional)

This changes the **board → portal ping**, not the original anonymous archive. Firebase mode sends the existing five-minute managed snapshot directly to an HTTPS Firebase Function. No Render request or wake-up is needed to accept it. The collector checks the device token, validates the measurements, and timestamps receipt with its server clock. The portal must still run to display data.

## 1. Prepare private storage

Use a **locked** Firebase Realtime Database instance, preferably separate from the legacy archive. Check billing first: deploying Functions requires Blaze; set budgets and monitor invocations and database bandwidth. Do not deploy to a database with public or untrusted parent grants. Admin SDK/service account access bypasses client rules. On a new dedicated instance the entire Rules tab should be:

```json
{"rules":{".read":false,".write":false}}
```

Do **not** paste this over the rules of an existing archive. It would break old clients. The existing `readings`, `decisions` and `serial_log` streams are independent and are never used to verify identity. Keep their rules private. No archive records are moved or deleted.

## 2. Deploy the collector

From `03_Core_OS_App`, with the Firebase CLI signed in to the intended project and Python 3.11 available:

```sh
python3.11 -m venv firebase_ping/venv
firebase_ping/venv/bin/python -m pip install -r firebase_ping/requirements.txt
# Use the exact private RTDB URL from the console, without a trailing slash.
printf 'ASTRA_FIREBASE_FLEET_URL=https://YOUR-INSTANCE.asia-southeast1.firebasedatabase.app\n' > firebase_ping/.env
firebase deploy --only functions:astra-ping --project YOUR-PROJECT-ID
```

Use the same project for the function and the private instance. Grant the runtime service account RTDB read/write access. The HTTPS endpoint must allow calls from boards (the handler authenticates `X-Device-Token`); the database itself must not be public. Use the `asia-southeast1-YOUR-PROJECT-ID.cloudfunctions.net/astraPing` endpoint, **not** the database hostname. Verify that a POST with a JSON object and no device token returns 403 before flashing. Never log request headers or device secrets.

## 3. Configure the portal

Deploy the backend revision containing `firebase_fleet.py`. Set these on the backend server only:

| Variable | Value |
|---|---|
| `ASTRA_FIREBASE_FLEET_URL` | Same private HTTPS database URL as in the function |
| `ASTRA_FIREBASE_PING_HOST` | `asia-southeast1-YOUR-PROJECT-ID.cloudfunctions.net` (host only, no path or scheme) |
| `GOOGLE_APPLICATION_CREDENTIALS` | Absolute path to a private mounted Google service account JSON file, e.g. `/etc/secrets/astra-firebase-service-account.json` |

The server identity now needs **write** access for enrollment and revocation, not just read access. Restrict it to the intended Firebase project. By default this credential also supplies the existing archive reader. If the sensor archive is in a different project, either grant this identity read access there or mount a separate read-only service account for the original sensor database as `/etc/secrets/astra-sensors.json` and set `ASTRA_FIREBASE_ARCHIVE_CREDENTIALS` to that path. Keep `GOOGLE_APPLICATION_CREDENTIALS` pointing to the fleet writer. Never replace it with the archive reader. No database rules need to be opened. Never put this JSON in Git, the app, firmware or a chat. Without Firebase on Render, new Core enrollments require a mounted persistent disk.

**Scope:** `fleet_v1/nodes/d_<id>` holds the enrollment, token hash, farm/owner snapshot at enrollment and latest authenticated ping. `fleet_v1/history/d_<id>` keeps up to 288 recent samples. Admin views and member inbox requests pull changes at most once per 30 seconds per server, retaining original times, on top of the portal's refresh interval. Research and Devices show synchronization state. A failed sync uses cached data; after 12 minutes only the online status expires. This is not a complete migration of SQLite. Keep a persistent disk and backups per `PLATFORM_ADMIN.md` for tickets, Core sessions, other farms, updates and legacy devices. `run_production.py` still enforces the storage checks. Do not enable new-database initialization on every restart.

## 4. Assign a physical board

1. **Farms → Register farm** under the farmer's account if necessary. Choose **Enroll device** on the correct farm and select **Firebase**. Use a fresh ID per physical board; existing Core devices are not silently migrated. Retire any previous enrollment once the replacement works.
2. Save all three private definitions from enrollment (`ASTRA_DEVICE_ID`, `ASTRA_DEVICE_TOKEN`, `ASTRA_FIREBASE_PING_HOST`) in that sketch's ignored `arduino_secrets.h`. Keep Wi-Fi settings. For ESP32, set `ASTRA_ROOT_CA` to the trusted root for the function host. For UNO R4 ensure the Wi-Fi module has current trusted certificates. Do not disable TLS verification.
3. Leave `ASTRA_ENABLE_OTA` off for telemetry-only installations. For Wi-Fi installs, redeploy the updated collector (old versions discarded the `ota` flag) and follow [signed OTA setup](PLATFORM_ADMIN.md#optional-signed-ota-installation). OTA-enabled Firebase devices first send the sensor report to Firebase, then make a separate HTTPS command poll to Core; the poll does not write a sample or change last seen. ESP32 needs both trusted roots and `ASTRA_BACKEND_HOST` for Core. Core availability and durable job/release storage are required for delivery, not for collecting pings. Diagnostics and USB notices remain Core-channel only. UNO's optional decision validation is separate from check-ins and remains off by default.
4. Flash the managed sketch by USB. Look for `[FIREBASE] Fleet ping ->` and HTTP 200. A 403 means check the ID, token, revocation and function invocation permissions. A successful **archive** write is not a successful **fleet** ping.
5. Check the private `latest/seen` (Unix seconds), then refresh **Devices** and **Research → All farms**. Verify on staging by stopping the portal for two snapshots, reopening it, checking farm ownership and verifying the original timestamps, not restart time. De-enroll a test node and confirm the function rejects further pings. Never test revocation on an operating installation.

## Durable registration, even before the first check-in

On Render, configure the **private** `ASTRA_FIREBASE_FLEET_URL` and server `GOOGLE_APPLICATION_CREDENTIALS` above for durable enrollment of both Core and Firebase devices. Core-only installations can omit `ASTRA_FIREBASE_PING_HOST`: no new Function or board flash is needed to back up the registry. Never use an archive with public client read/write permissions. Without Firebase, Render enrollment requires `ASTRA_FLEET_DB` on a mounted persistent volume, not just a path on the ephemeral filesystem. This does not waive the production launcher's separate disk requirements.

The backend stores the device ID, model, enrollment time, farm/account assignment and token **hash** before returning the token. Core records use `channel=core` and `core_hash`, not a Firebase collector credential. Existing active Core registrations still present locally are backed up at startup/sync without changing tokens. Check **Devices → Show all → Enrolled** for `Firebase registered` and confirm Firebase sync before replacing a disk. Already lost records cannot be recovered from anonymous archive labels.

Waiting and offline registrations do not expire. Last contact changes status only. Core's last-seen timestamp is copied on registry sync, not a replacement for local sample history. After loss of the local database, a recovered Core registration can show a last-seen time while firmware, mode and vitals are blank until the next authenticated Core check-in. This does not prove that OTA is disabled or that the board stopped sending. Use a persistent volume to retain Core samples across redeploys. The administrator can explicitly de-enroll a board or remove its farm. The retired identity stays reserved for audit; the old credential is invalid. A failed private registry write blocks issuance rather than silently creating a local-only credential.

## Diagnosing a registered board with no verified check-in

Overview, Devices and Research compare active IDs with the latest 500 records in the original `/readings` archive (30-second cache). Only timestamps in the past 12 minutes since enrollment count. A matching upload or an authenticated check-in counts an enrolled device once as Online. Sensor-only activity is labeled unverified. These unauthenticated hints never set `seen`, populate verified readings or enable OTA. If the archive is unavailable, check that the Render service account has read access to the original sensor project as well as fleet access. Do not make either database public.

Devices shows recent Core check-in rejections for a matching ID: 403 indicates rejected credentials; 400 indicates invalid report data; 503 indicates that storage or registry verification was unavailable. If full registry sync has failed or not run yet and the local device is absent, Core can verify a single enrollment directly against its private Firebase record. This does not override any existing or revoked identity. These hints are held in memory on the receiving server for display within the 12-minute window. A claimed ID is not proof of the sender. No rejection does not imply success: check Render logs for `POST /api/fleet/check-in` and the board's `[WIFI] Snapshot response` at the same time. `[FIREBASE] Snapshot pushed` is a separate upload.

### Check the sketch before replacing a credential

Open the trusted HTTPS backend's **Admin → Devices → Check setup** for the exact enrolled ID. Select the local `arduino_secrets.h` next to the sketch. The browser checks simple quoted definitions, not conditional preprocessing or the binary on the board. It compares a one-way fingerprint to the active Core enrollment (or Firebase collector registration) and checks the channel. The header and token are not uploaded. This is read-only and does not mark the device online. A Core match uses the local verifier even if cloud synchronization is failing; check the sync warning separately.

If the header matches, compare the flashed device ID and channel in Serial Monitor with the enrollment. A `403` on Core check-in indicates authentication failed, `400` indicates invalid request data, and no response does not establish a rejected token. Do not use the stored SHA-256 digest as a token or share the private header.

### UNO R4 WiFi cold-start test (2.0.12)

Extract the updated starter ZIP into a new folder. Keep your existing private `arduino_secrets.h`, including the enrollment, Wi-Fi, channel, CA and OTA settings; change `ASTRA_FIRMWARE_VERSION` to `2.0.12` (or a higher unused version). Use the current Arduino Renesas UNO Boards package. With the pump load disconnected, flash once by USB. Confirm the version and normal check-in. Power off, turn the access point off, power the UNO from a stable supply without opening Serial Monitor, then restore the access point a minute later. Check for a new verified report, not just the previously cached Online badge.

The sketch starts station association before BLE and checks for DHCP independently of five-minute sampling. It allows 20 seconds per join then waits 5, 10, 20 and at most 30 seconds before subsequent attempts. An offline scheduled report is replaced by one fresh report when the lease arrives. Failed destinations are retried after a minute when idle; after a station rejoin, outstanding failed destinations receive a fresh report immediately. Repeated dual-path connection failures use 5–30 second station backoff. A Firebase archive POST is only retried when the earlier connection failed before starting the POST; lost POST responses are not replayed. If both HTTPS connects fail twice, the station rejoins; loss of association or DHCP still starts recovery immediately. On a failed connect, an idle board probes DNS for that host. DNS success does not prove internet or certificate availability. Compare with a separate 2.4 GHz hotspot if both hosts repeatedly fail. `[FIREBASE] Snapshot response` is the separate archive endpoint; check for HTTP 2xx. An HTTP rejection is not a radio outage. Check Serial Monitor at 115200 for `[WIFI] Connected. IP:`, `[WIFI] Snapshot response` (Core), or `[FIREBASE] Fleet ping` (Firebase). Repeated startup banners without a manual reset suggest the board itself is resetting; check power separately from authentication.

These changes require USB flashing the updated sketch (or a previously verified OTA path); changing Core alone does not update the board. They cannot guarantee a report when the modem, network, Firebase or Core remains unreachable. An OTA offer that receives no download authorization is marked unconfirmed by Core on Admin refresh even without a board report.
