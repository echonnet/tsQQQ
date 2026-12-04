#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="${FUTU_HELPER_IMAGE:-hsi-mvp:local}"
RSA="${FUTU_RSA_HOST_PATH:-/home/user/tradebot/hsi_mvp/secrets/opend_rsa_private.pem}"

if [[ ! -f "$RSA" ]]; then
  echo "Futu RSA key not found: $RSA" >&2
  exit 2
fi
if ! docker network inspect tradebot-net >/dev/null 2>&1; then
  echo "Docker network tradebot-net not found; refusing to create or modify runtime resources." >&2
  exit 2
fi

docker run --rm \
  --network tradebot-net \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=256m \
  --tmpfs /home/appuser/.com.futunn.FutuOpenD:rw,nosuid,size=64m \
  -v "$ROOT:/workspace:rw" \
  -v "$RSA:/etc/opend/keys/opend_rsa_private.pem:ro" \
  --entrypoint python \
  "$IMAGE" /workspace/scripts/download_data.py

python3 "$ROOT/scripts/build_features.py"
python3 "$ROOT/scripts/backtest.py" --splits train validation
