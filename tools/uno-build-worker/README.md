# UNO per-device build primitive (experimental)

This is a starting point for the proposed Admin workflow, **not a production
service and not firmware to install**. `build_one` takes one approved digest of
the checked-in UNO sketch, device ID, original enrollment token, Wi-Fi details,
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

Only the fixed checked-in sketch is accepted, not an uploaded `.ino`, include
files or arbitrary compilation flags. User code and Arduino library build hooks
can execute code at build time; an internet-facing build service needs a separate
sandbox, limited resources, pinned toolchain/libraries, no ambient cloud keys or
network access, authenticated jobs and secure artifact transfer. This module
provides none of those controls itself. It is not integrated with Admin, a job
queue, secret vault, signing, upload, reports, BLE or notifications. It does not
recover original tokens from hashes, persist credentials, or prove BLE changes
survive OTA. Builds still hard-code the supplied Wi-Fi credentials, and require
an explicit reconciliation strategy before any real use.

Run host tests: `python tools/uno-build-worker/test_worker.py`. GitHub Actions
also compiles two real images with synthetic identities and a synthetic CA;
these images are intentionally not uploaded as artifacts. The approved source
hash must be bound to a trusted job, not accepted from an untrusted build client.

The compiler receives only an allowlist of toolchain-related environment variables, not backend secrets. This is defense in depth, not isolation: a same-user compiler can still read files and process resources. Use a separately sandboxed worker with restricted filesystem and network access.
