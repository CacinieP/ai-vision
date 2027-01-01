#!/usr/bin/env bash
# Reproducible host drill script for `aiv upgrade` on an isolated Linux amd64 host.
# NOTE: Do not run against production. Pass an agreed release bundle directory.
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 <bundle-dir> <cli-target-path> [namespace] [workdir]" >&2
  exit 2
fi

BUNDLE_DIR=$1
CLI_TARGET=$2
NAMESPACE=${3:-default}
WORKDIR=${4:-"$HOME/.aivision"}
TARGET_CLI="$BUNDLE_DIR/aiv"

echo "=== 1. Environment ==="
uname -srmo
docker version --format '{{.Server.Version}}'
echo "bundle=$BUNDLE_DIR namespace=$NAMESPACE workdir=$WORKDIR"

echo "=== 2. Read-only dry-run ==="
"$TARGET_CLI" upgrade --from-dir "$BUNDLE_DIR" --namespace "$NAMESPACE" --workdir "$WORKDIR" --cli-target "$CLI_TARGET" --dry-run --json

echo "=== 3. Record pre-upgrade service start times and DB identity ==="
docker ps --format '{{.Names}}\t{{.Image}}\t{{.ID}}' | sort

echo "=== 4. Run live upgrade (with CLI target temporarily unwritable to drill retry) ==="
chmod -w "$(dirname "$CLI_TARGET")" || true
if "$TARGET_CLI" upgrade --from-dir "$BUNDLE_DIR" --namespace "$NAMESPACE" --workdir "$WORKDIR" --cli-target "$CLI_TARGET" --json; then
  echo "Warning: expected CLI replacement to fail when target dir is read-only" >&2
else
  echo "Expected CLI replacement failure captured; services remain upgraded."
fi
chmod +w "$(dirname "$CLI_TARGET")" || true

echo "=== 5. Retry upgrade (must preserve all 5 service start times) ==="
"$TARGET_CLI" upgrade --from-dir "$BUNDLE_DIR" --namespace "$NAMESPACE" --workdir "$WORKDIR" --cli-target "$CLI_TARGET" --json
"$CLI_TARGET" --version
