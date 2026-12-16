#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

AUDIT=$(mktemp -d /tmp/web-functional.XXXXXX)
trap 'rm -rf -- "$AUDIT"' EXIT

mkdir -p "$AUDIT/serving" "$AUDIT/tests"
cp -a serving/web "$AUDIT/serving/"

for test in tests/web_*.py; do
  [ "$test" = "tests/web_style_compare.py" ] && continue
  cp "$test" "$AUDIT/tests/"
done

podman run --rm \
  --shm-size=512m \
  -v "$AUDIT:/audit:Z" \
  -w /audit \
  mcr.microsoft.com/playwright/python:v1.66.0-noble \
  bash -ec '
    pip install -q --root-user-action=ignore playwright==1.66.0

    for test in tests/web_*.py; do
      echo "=== $test ==="
      python "$test"
    done

    echo "ALL WEB FUNCTIONAL TESTS PASSED"
  '
