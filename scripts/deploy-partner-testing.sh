#!/usr/bin/env bash
# Deliberately fixed to liono's existing partner deployment; no secrets on argv.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
exec "$ROOT/../iam-sra-observable-assistant/.runtime/hosted-python/bin/python" "$ROOT/scripts/partner_deployment.py" "$@"
