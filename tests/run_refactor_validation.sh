#!/usr/bin/env bash
# Validate the working tree against the selected pre-refactor commit.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
BASELINE=${1:?Usage: tests/run_refactor_validation.sh BASELINE_COMMIT}
BASELINE=$(git rev-parse --verify "$BASELINE^{commit}")
AUDIT=$(mktemp -d /tmp/zd-refactor-validation.XXXXXX)
trap 'rm -rf -- "$AUDIT"' EXIT
mkdir -p "$AUDIT/before" "$AUDIT/after/serving"
git archive "$BASELINE" serving/api | tar -x -C "$AUDIT/before"
cp -a serving/api "$AUDIT/after/serving/"
cp -a tests "$AUDIT/after/"
# Do not use any live mounts or real database/network settings.
API_IMAGE=${API_TEST_IMAGE:-$(podman inspect zerodefect-dev-api_api_1 --format '{{.Image}}')}
echo "=== Prepare API test dependencies ==="
mkdir -p "$AUDIT/wheels"

podman run --rm --pull=never   --entrypoint /bin/sh   -v "$AUDIT/wheels:/wheels:Z"   "$API_IMAGE" -ec '
    python -m pip download       --only-binary=:all:       --dest /wheels       httpx==0.28.1
  '

echo "=== API contract and backend regression ==="
podman run --rm --pull=never --network none \
  --entrypoint /bin/sh \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e LOT_TEST_DSN= \
  -e INFERENCE_DB_HOST= -e INFERENCE_DB_USER= -e INFERENCE_DB_NAME= -e INFERENCE_DB_PASSWORD= \
  -v "$AUDIT:/audit:Z" -w /audit/after "$API_IMAGE" -ec '
    python -m pip install       --no-index       --find-links=/audit/wheels       httpx==0.28.1

    python -c "import fastapi, httpx, mlflow, psycopg, pwdlib"
    PYTHONPATH=/audit/before/serving/api python tests/api_contract_snapshot.py > /audit/before.json
    export PYTHONPATH=/audit/after/serving/api
    python tests/api_contract_snapshot.py > /audit/after.json
    python tests/expected_api_contract.py < /audit/before.json > /audit/expected.json
    diff -u /audit/expected.json /audit/after.json
    echo "API CONTRACT MATCH (excluding retired automation job endpoints)"
    python -m compileall -q serving/api
    python tests/api_composition_smoke.py
    python tests/probe_inference_http.py
    python -m unittest discover -s tests -p "test_*.py"
  '

echo "=== JavaScript lint ==="
mkdir -p "$AUDIT/lint"
cp -a serving/web/assets/zerodefect-ui "$AUDIT/lint/"
cat > "$AUDIT/lint/eslint.config.mjs" <<'JS'
import globals from "globals";
export default [{
  files: ["zerodefect-ui/**/*.js"],
  languageOptions: { ecmaVersion: "latest", sourceType: "script", globals: globals.browser },
  rules: { "no-undef": "error", "no-unused-vars": ["error", {args:"none",caughtErrors:"none"}] }
}];
JS
podman run --rm -v "$AUDIT/lint:/audit:Z" -w /audit \
  docker.io/library/node:22-bookworm-slim bash -ec '
    npm install --no-audit --no-fund eslint@9.39.1 globals@16.5.0
    npx eslint zerodefect-ui/*.js --max-warnings=0
  '
echo "=== Browser regression ==="
./tests/run_web_functional.sh
git diff --check
echo "REFACTOR VALIDATION PASSED"
