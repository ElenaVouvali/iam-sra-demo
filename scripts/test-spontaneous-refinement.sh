#!/usr/bin/env bash
# Offline contracts only: never starts a hosted interview or public deployment.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PY=${IAM_API_PYTHON:-$ROOT/../iam-sra-observable-assistant/.runtime/hosted-python/bin/python}
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
"$PY" -m pytest -q tests/test_final_candidate_usability.py tests/test_spontaneous_refinement.py tests/test_architecture_providers.py tests/test_minimal_assessment_pipeline.py tests/test_natural_conversation.py tests/test_architecture_records.py
export PATH="$ROOT/../.tools/node-v22.23.5/bin:$PATH"
npm --prefix app run check:chat
node --experimental-vm-modules app/tests/use_assessment.test.mjs
VITE_PARTNER_REVIEW=1 npm --prefix app run build
