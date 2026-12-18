# Common-image identity: research prototype only

**Do not flash this prototype.** Experimental integration exists in an isolated generated sketch and a disabled-by-default
Admin workflow; it does not prove an existing board can be safely migrated. Existing
firmware embeds a board's ASTRA ID, token, SSID and password in code flash.
Installing one of those images on another board copies its credentials.

The intended destination is one common application plus separately provisioned
per-board identity/network configuration. A *trusted, device-specific migration*
must save and read back the credentials before any common image can be offered.
The device must then report readiness over an authenticated check-in; older
firmware must be refused a common image. This reported capability is operational
evidence, not hardware attestation. No credential should be logged or sent to a
new service; never use an Arduino Cloud credential as an ASTRA credential.

`identity_store.h` is an isolated experiment for two checksummed identity copies
in RA4 data flash, designed to leave the crop profile's first 1024-byte block
untouched. Arduino Renesas core 1.5.3 declares 8 KiB data flash and 1024-byte
logical blocks for UNO R4 WiFi; the production core and actual board must be
verified before any use. The records contain **plaintext secrets**, like current
application binaries; a CRC detects accidental corruption, not tampering, and
provides no confidentiality. Never output records or credentials in logs.

The abstract storage wrapper is intentionally not supplied: `EEPROM.put` alone
does not prove durable writes or power-loss safety. The C++ fake models block
erasure/interruption and tests invalid/corrupt/conflicting slots, explicit
recovery of a torn *initial* write, read-back, and crop-block isolation. Those
are simulations, not Arduino driver or hardware proof. A common build must fail
closed on missing/conflicting/corrupt records; it must not fabricate an identity.

`test_shared_rollout.py` signs the **same synthetic bytes** separately for 1000
simulated device IDs and stages them with the current backend. This demonstrates
that per-device signatures can bind one common digest and that authentication
remains per device. The server currently has a 500-device queue limit, so the
test uses two separately confirmed batches. Staging currently duplicates the
image per device, including on Supabase; this test does not prove economical
Render Free performance, persistent history, scalability in production, safe
migration, or a real firmware update.

Before this can ship: establish exact OTA RA4 data-flash preservation by source
and real-board tests (including interrupted programming), independently verify
storage atomicity, protect credentials and crop data, design a migration for
already-installed builds without copying identities, add authenticated readiness
and a true one-upload Admin flow, and test staged rollouts and recovery. Until then,
keep using device-specific images; do not flash a common or migration candidate.

## Experimental migration-template generator (not for installation)

`make_candidate.py` produces an isolated sketch from the checked-in production
source, with a bootstrap build mode and a separate common build mode. In the
bootstrap binary, a single fixed marker can be replaced locally with a
checksummed per-device record. `personalize.py` can create 1000 different test
outputs from that *one compiled template* and a private local manifest. It never
uploads, signs, or contacts a service. The manifest and output contain plaintext
Wi-Fi and device credentials, and require protected local storage. Existing
credential hashes in Core are not enough to reconstruct these original secrets.

The common-mode experiment contains no bootstrap marker and reads its settings
from data flash. It reports an authenticated `identity_ready` boolean only if
both records validate and match. One surviving record allows operation but does
not assert readiness. The experimental server path checks this field at staging, queueing and offer;
it is disabled by default and the report is not hardware attestation. The candidate currently supports
Core check-in only and fails closed if a Firebase ping host is present.

These are build/test candidates, not a ready migration system. In particular, the device-specific bootstrap only retries a torn first write when the remaining
bytes are consistent with its own provisioned record; unrelated corruption still
fails closed. That recovery and RA4 data-flash survival during OTA have not been
proven on real hardware. Until
both are addressed, do not flash these candidates or use their outputs. The build
version is deliberately `0.0.0`; it is not a release.

### OTA data-flash investigation

Arduino's public Renesas bootloader source at commit
`581a59d0d9aa8e9ad21a43d62ea6fd063bc5fe19` handles SAM-BA `X` by
acknowledging it, while `Y` erases and writes at `SKETCH_FLASH_OFFSET + arg1`
(`src/bossa.c`). The checked UNO R4 WiFi bridge BOSSA writer sends sketch-page
offsets. This is evidence that this source's normal sketch programming targets
code flash rather than the RA4 data-flash region at `0x40100000`.
It is **not** proof that a particular board runs this exact bootloader revision,
that every update/recovery path behaves the same, or that interrupted writes and
actual credential records are preserved. The earlier physical OTA logs show the
crop profile being loaded before and after the update, which is useful evidence
for that test but not a qualification of this new identity store.

The CI build compiled both candidate modes on UNO R4 WiFi and verified the
bootstrap marker appears once and the common build has none. Host tests also
run the actual candidate initializer against fake EEPROM across separate process
restarts: two identities conflict rather than overwrite each other, and a
single surviving slot does not assert redundant readiness. These are still not
physical flash, power-loss, TLS, provisioning or OTA tests.

### Experimental Admin workflows

Both Admin experiment buttons require `ASTRA_EXPERIMENTAL_SHARED_OTA=1`, but
do not enable it on a production deployment or flash the resulting images.
Migration accepts one bootstrap BIN and a private JSON array with `device`,
`token`, `ssid`, and `password` per selected device. The browser validates
enrollment fingerprints before upload, personalizes and signs each image,
and requires a separate queue confirmation. Tokens cannot be recovered from
server hashes; Firebase check-in is not supported by this candidate. The
manifest stays in the browser, **but each uploaded personalized release
contains plaintext device and Wi-Fi secrets**; protect release storage.
The candidate is deliberately built as version `0.0.0`, so the prototype is
not an installable upgrade.

The common workflow checks a format marker and authenticated readiness, and
signs the same digest separately for every device. The marker is only a hint,
not proof that an image is safe or credential-free. Staging still uploads and
stores the image once per device; therefore it does **not** meet the target of
one fleet upload. Queuing is transactional only within each 500-device chunk;
partial batches must be reviewed after a failure. Storage and queue operations
are not collectively atomic and Render-local SQLite is not durable.
