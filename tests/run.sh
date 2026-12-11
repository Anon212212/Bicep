#!/usr/bin/env bash
# Run every offline check: what CI runs (.github/workflows/bicep.yml).
#
#   tests/run.sh
#
#   1. build + lint every template (any linter warning fails)
#   2. build every parameter file against its template
#   3. unit tests for lib/*.bicep (bicep test)
#   4. Well-Architected / NIS2 / DORA guardrails over the compiled templates
#   5. pre-deploy plan for the example environment (dry run, no Azure)
#   6. shellcheck, when installed
#   7. the designer's tests (gui/tests), when pytest is installed
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
if command -v bicep >/dev/null 2>&1; then
  BICEP=(bicep)
  FILE_FLAG=()
else
  BICEP=(az bicep)
  FILE_FLAG=(--file)
fi
FAILED=()

step() { echo; echo "── $1"; }
# The linter fetches nothing, but some networks print proxy notices: ignore those lines.
diagnostics() { grep -E ': (Warning|Error) ' | sort -u; }

step "Build and lint templates"
while IFS= read -r f; do
  out="$("${BICEP[@]}" build "${FILE_FLAG[@]}" "$f" --stdout 2>&1 >/dev/null | diagnostics)"
  if [[ -n "$out" ]]; then echo "$out"; FAILED+=("build $f"); else echo "  ok  $f"; fi
done < <(git ls-files -co --exclude-standard '*.bicep' | grep -v '^tests/')

step "Build parameter files"
while IFS= read -r f; do
  out="$("${BICEP[@]}" build-params "${FILE_FLAG[@]}" "$f" --stdout 2>&1 >/dev/null | diagnostics)"
  if [[ -n "$out" ]]; then echo "$out"; FAILED+=("build-params $f"); else echo "  ok  $f"; fi
done < <(git ls-files -co --exclude-standard '*.bicepparam')

step "Unit tests (lib)"
for f in tests/*.tests.bicep; do
  "${BICEP[@]}" test "${FILE_FLAG[@]}" "$f" 2>&1 | grep -E '^\[|Evaluation|Assertion|All ' || true
  [[ ${PIPESTATUS[0]} -eq 0 ]] || FAILED+=("test $f")
done

step "Guardrails"
python3 tests/guardrails.py || FAILED+=("guardrails")

step "Pre-deploy plan (dry run)"
if scripts/pre-deploy.sh environments/production.bicepparam --dry-run >/dev/null 2>&1; then
  echo "  ok  scripts/pre-deploy.sh environments/production.bicepparam --dry-run"
else
  scripts/pre-deploy.sh environments/production.bicepparam --dry-run 2>&1 | tail -20
  FAILED+=("pre-deploy dry run")
fi

if command -v shellcheck >/dev/null 2>&1; then
  step "shellcheck"
  if shellcheck scripts/*.sh tests/*.sh; then echo "  ok"; else FAILED+=("shellcheck"); fi
fi

if python3 -c 'import pytest' >/dev/null 2>&1; then
  step "Designer (gui/tests)"
  # -p no:cacheprovider: leave no .pytest_cache in the repo
  python3 -m pytest gui/tests -q -p no:cacheprovider || FAILED+=("designer tests")
else
  step "Designer (gui/tests): skipped, pytest not installed (pip install -r gui/requirements-dev.txt)"
fi

echo
if [[ ${#FAILED[@]} -gt 0 ]]; then
  echo "FAILED: ${FAILED[*]}"
  exit 1
fi
echo "All checks passed."
