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
network access, authenticated jobs and secure artifact transfer. The primitive alone provides none of those controls; the optional container
adapter below adds some isolation. The Admin flow integrates this primitive with
the vault, browser signing and staging, but it is not a durable job queue. It does not
recover original tokens from hashes, persist credentials, or prove BLE changes
survive OTA. Builds still hard-code the supplied Wi-Fi credentials, and require
an explicit reconciliation strategy before any real use.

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
recommended. This prototype launches a local Docker daemon; it is not a
separate hosted queue, multi-worker scheduler, or durable job service. Render
Free generally cannot be assumed to provide Docker. Browser signing and separate
`INSTALL` remain required. The image must be built again after an approved sketch
change; the source digest is checked in both backend and container. No hardware
safety claim follows from compilation.
