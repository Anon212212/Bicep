#!/usr/bin/env bash
# Evaluate Bicep expressions offline and print them as one JSON object.
#
#   scripts/bicep-eval.sh <<'EOF'
#   import * as naming from 'lib/naming.bicep'
#   param names = naming.platformNames('contoso', 'prod', 'northeurope', '<sub>', '<sub>')
#   EOF
#
# Reads `import` and `param` lines on stdin (import paths relative to the repo
# root), evaluates them with `bicep build-params` and a `using none` parameter
# file, and prints {"<param>": <value>, ...}. Nothing is deployed and no Azure
# sign-in is needed. Used by scripts/pre-deploy.sh, so the scripts derive names
# with exactly the functions the templates use.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if command -v bicep >/dev/null 2>&1; then
  BICEP=(bicep build-params)
elif command -v az >/dev/null 2>&1; then
  BICEP=(az bicep build-params --file)
else
  echo "bicep-eval: install the Bicep CLI (or the Azure CLI with 'az bicep install')" >&2
  exit 1
fi

TMP_DIR="$(mktemp -d "$REPO_ROOT/.bicep-eval.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT
# Evaluation only: the repository's linter rules don't apply to this scratch file.
echo '{ "analyzers": { "core": { "enabled": false } } }' > "$TMP_DIR/bicepconfig.json"

{
  echo "using none"
  # The temporary file sits one level below the repo root.
  sed -E "s#^(import .* from ')([^']+)'#\1../\2'#"
} > "$TMP_DIR/eval.bicepparam"

OUT="$("${BICEP[@]}" "$TMP_DIR/eval.bicepparam" --stdout 2>"$TMP_DIR/stderr")" || {
  cat "$TMP_DIR/stderr" >&2
  exit 1
}

python3 -c '
import json, sys
params = json.loads(json.loads(sys.stdin.read())["parametersJson"])["parameters"]
print(json.dumps({k: v.get("value") for k, v in params.items()}))
' <<<"$OUT"
