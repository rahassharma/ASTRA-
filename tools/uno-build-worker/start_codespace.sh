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
for command in docker arduino-cli; do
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
arduino-cli lib install 'Crypto@0.4.0'
context="$(mktemp -d /tmp/astra-worker-context.XXXXXX)"
trap 'rm -rf -- "$context"' EXIT
python tools/uno-build-worker/make_context.py --context "$context" \
  --arduino-cli "$(command -v arduino-cli)" --arduino-data "$HOME/.arduino15" \
  --arduino-libraries "$HOME/Arduino/libraries"
docker build -t astra-uno-worker "$context"
export ASTRA_WORKER_IMAGE="$(docker image inspect astra-uno-worker --format '{{.Id}}')"
export ASTRA_APPROVED_WORKER_IMAGE="$ASTRA_WORKER_IMAGE"
printf '\nSet Render ASTRA_APPROVED_WORKER_IMAGE to this image ID and deploy the same commit:\n%s\n\n' "$ASTRA_WORKER_IMAGE"
echo 'Keep this terminal and Codespace running while builds are needed.'
python tools/uno-build-worker/run_durable_worker.py
