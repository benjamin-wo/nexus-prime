#!/usr/bin/env bash
# Every check GitHub runs (.github/workflows/ci.yml), on this machine: one command for people and
# agents. tests/unit/test_check_script.py fails if the two drift apart.
#
#   scripts/check.sh          everything
#   scripts/check.sh quick    lint, format and types only (about a minute), for while you work
#   scripts/check.sh python   the server: lint, format, types, tests
#   scripts/check.sh web      the web app: types, unit tests, build, browser tests, block checks
#   scripts/check.sh mobile   the mobile app: types
#
# The server's database tests need TEST_DATABASE_URL, a Postgres where the user may create
# databases. Without it pytest would skip them, so this stops instead of passing by mistake.
# JOBS sets how many parts the server tests are split into (default: up to 4, one per core).
set -uo pipefail
cd "$(dirname "$0")/.."

what="${1:-all}"
logs="$(mktemp -d)"
failed=0
started=$(date +%s)

# step <name> <command>: run it, keep its output, say how it went; show the output if it failed.
step() {
  local name="$1" from
  shift
  from=$(date +%s)
  if bash -o pipefail -c "$*" >"$logs/$name.log" 2>&1; then
    echo "ok    $name ($(($(date +%s) - from))s)"
  else
    echo "FAIL  $name ($(($(date +%s) - from))s): $*"
    tail -n 60 "$logs/$name.log" | sed 's/^/      /'
    return 1
  fi
}

# together <pid...>: wait for each; any failure fails the run.
together() { for pid in "$@"; do wait "$pid" || failed=1; done; }

python_static() {
  step ruff "uv run ruff check ." & local a=$!
  step format "uv run ruff format --check ." & local b=$!
  step mypy "uv run mypy" & local c=$!
  together $a $b $c
}

python_tests() {
  if [ -z "${TEST_DATABASE_URL:-}" ]; then
    echo "FAIL  pytest: set TEST_DATABASE_URL (see the top of this script)"
    failed=1
    return
  fi
  local cores jobs pids=() i files
  cores=$(getconf _NPROCESSORS_ONLN)
  jobs="${JOBS:-$((cores < 4 ? cores : 4))}"
  # The files dealt out like cards: each goes to exactly one part.
  for ((i = 0; i < jobs; i++)); do
    files=$(find tests -name 'test_*.py' | sort | awk -v n="$jobs" -v i="$i" 'NR % n == i' | tr '\n' ' ')
    step "pytest-$((i + 1))-of-$jobs" "uv run pytest -q $files" &
    pids+=($!)
  done
  together "${pids[@]}"
}

web() {
  step web-types "cd web && npm run typecheck" & local a=$!
  step web-tests "cd web && npm test" & local b=$!
  together $a $b
  if ! step web-build "cd web && npm run build"; then failed=1; return; fi
  step web-no-lab "cd web && test ! -e dist/lab.html && ! grep -rlE 'data-lab-example|data-lab-ready' dist" || failed=1
  if [ -z "${PLAYWRIGHT_CHROMIUM_PATH:-}" ] && [ -x /opt/pw-browsers/chromium ]; then
    export PLAYWRIGHT_CHROMIUM_PATH=/opt/pw-browsers/chromium # Claude Code's cloud machines
  fi
  # Playwright would use a preview that is already running, of another copy or about to stop.
  if (exec 3<>/dev/tcp/localhost/4173) 2>/dev/null; then
    echo "FAIL  web-e2e: something is already serving port 4173; stop it first"
    failed=1
    return
  fi
  step web-e2e "cd web && npm run e2e -- --trace off" || failed=1
  step web-blocks "cd web && npm run e2e:blocks -- --trace off" || failed=1
}

mobile() { step mobile-types "cd mobile && { test -d node_modules || npm ci; } && npx tsc --noEmit" || failed=1; }

case "$what" in
  quick)
    step web-types "cd web && npm run typecheck" & w=$!
    python_static
    together $w
    ;;
  python) python_static; python_tests ;;
  web) web ;;
  mobile) mobile ;;
  all) python_static; python_tests; web; mobile ;;
  *) sed -n '2,14p' "$0"; exit 2 ;;
esac

if [ "$failed" -eq 0 ]; then
  echo "All checks passed ($what, $(($(date +%s) - started))s)."
  rm -rf "${logs:?}"
else
  echo "Checks failed ($what). Full output: $logs"
fi
exit "$failed"
