#!/usr/bin/env bash
# Start an on-demand worker in an operator-controlled Codespace.
# The operator must configure the same image ID on the web service.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PATH="$HOME/.local/bin:$PATH"

for name in ASTRA_FLEET_POSTGRES_URL ASTRA_CREDENTIAL_VAULT_KEY ASTRA_OTA_PUBLIC_KEY ASTRA_OTA_CA_PEM ASTRA_OTA_BUCKET SUPABASE_SERVICE_ROLE_KEY; do
  if [[ -z "${!name:-}" ]]; then echo "Missing Codespaces secret: $name" >&2; exit 1; fi
done
for file in "$HOME/supabase-ca.crt" "$HOME/.astra-ota-seed" "$HOME/.astra-worker-venv/bin/activate"; do
  if [[ ! -f "$file" ]]; then echo "Required worker file missing: $file" >&2; exit 1; fi
done
for command in docker; do
  if ! command -v "$command" >/dev/null; then echo "Missing worker dependency: $command" >&2; exit 1; fi
done
# shellcheck disable=SC1091
source "$HOME/.astra-worker-venv/bin/activate"
export PGSSLROOTCERT="$HOME/supabase-ca.crt"
export ASTRA_BUILD_DATABASE_URL="$ASTRA_FLEET_POSTGRES_URL"
export ASTRA_EXPERIMENTAL_NATIVE_FLEET=1 ASTRA_MANAGED_BUILDER=1
export ASTRA_MANAGED_BUILDER_MODE=durable ASTRA_MANAGED_AUTO_STAGE=1
export ASTRA_OTA_SIGNING_SEED="$(cat "$HOME/.astra-ota-seed")"

# Fail before advertising a worker with a different OTA key.
python - <<'PY'
import sys
sys.path.insert(0, '03_Core_OS_App')
from durable_build import load_auto_signer
try:
    load_auto_signer()
except ValueError:
    raise SystemExit('Worker signing key does not match the configured public key.') from None
PY
# A persistent Codespace normally retains its Docker image. Remember its exact
# content-addressed ID, not just a mutable tag; never silently change Render's pin.
image_file="$HOME/.astra-worker-image-id"
image=""
if [[ "${ASTRA_REBUILD_WORKER:-0}" != "1" ]]; then
  if [[ -f "$image_file" ]]; then
    image="$(cat "$image_file")"
    if [[ ! "$image" =~ ^sha256:[a-f0-9]{64}$ ]] || ! docker image inspect "$image" >/dev/null 2>&1; then
      echo 'The saved worker image is missing. Restore the same image, or explicitly rebuild with ASTRA_REBUILD_WORKER=1 and update Render.' >&2
      exit 1
    fi
  elif docker image inspect astra-uno-worker >/dev/null 2>&1; then
    # First run after upgrading this script: adopt the previously built image.
    image="$(docker image inspect astra-uno-worker --format '{{.Id}}')"
  fi
fi
if [[ -n "$image" ]]; then
  expected_bundle="$(python -c 'import sys;sys.path.insert(0,"tools/uno-build-worker");import worker;print(worker.bundle_digest())')"
  actual_bundle="$(docker run --rm --network none --entrypoint python "$image" -B -c 'import worker;print(worker.bundle_digest())')" || {
    echo 'Could not verify the saved worker image; it was not replaced.' >&2; exit 1;
  }
  if [[ "$expected_bundle" != "$actual_bundle" ]]; then
    echo 'The saved image contains different worker source. Explicitly rebuild with ASTRA_REBUILD_WORKER=1 and update Render.' >&2
    exit 1
  fi
  echo 'Reusing the verified existing worker image; its SHA-256 is unchanged.'
else
  if ! command -v arduino-cli >/dev/null; then echo 'Missing worker dependency: arduino-cli' >&2; exit 1; fi
  arduino-cli lib install 'Crypto@0.4.0'
  context="$(mktemp -d /tmp/astra-worker-context.XXXXXX)"
  trap 'rm -rf -- "$context"' EXIT
  python tools/uno-build-worker/make_context.py --context "$context" \
    --arduino-cli "$(command -v arduino-cli)" --arduino-data "$HOME/.arduino15" \
    --arduino-libraries "$HOME/Arduino/libraries"
  docker build -t astra-uno-worker "$context"
  image="$(docker image inspect astra-uno-worker --format '{{.Id}}')"
  echo 'A worker image was built. If the ID differs from Render, update Render and redeploy.'
fi
if [[ ! "$image" =~ ^sha256:[a-f0-9]{64}$ ]]; then echo 'Invalid Docker image ID.' >&2; exit 1; fi
printf '%s\n' "$image" > "$image_file"
chmod 600 "$image_file"
export ASTRA_WORKER_IMAGE="$image" ASTRA_APPROVED_WORKER_IMAGE="$image"
printf '\nWorker image ID (must match Render ASTRA_APPROVED_WORKER_IMAGE):\n%s\n\n' "$ASTRA_WORKER_IMAGE"
echo 'Keep this terminal and Codespace running while builds are needed.'
python tools/uno-build-worker/run_durable_worker.py
