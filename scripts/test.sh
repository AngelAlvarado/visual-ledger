#!/usr/bin/env bash
# Every test, in one command.
#
#   bash scripts/test.sh
#
# Five suites, because the code spans three runtimes and a browser-shaped
# page. No dependencies beyond python3 and node: the renderer is stdlib
# Python, the page harness is a shim DOM, and the extension is loaded
# against a stubbed editor.
set -uo pipefail
cd "$(dirname "$0")/.."

fail=0
run() {
  printf '\n\033[1m== %s\033[0m\n' "$1"; shift
  if "$@"; then :; else fail=1; printf '\033[31m   FAILED\033[0m\n'; fi
}

run "unit tests (python)" python3 -m unittest discover -s tests -q

# Warnings the other suites never look at. An invalid escape sequence is a
# warning now and a SyntaxError on some future Python.
run "sources compile clean" python3 scripts/check_compile.py

# block_md cannot loop forever. Separate from the unit tests because it
# needs a wall-clock alarm, which unittest does not express well.
run "renderer self-test" python3 scripts/ledger.py --selftest

# The page's own JavaScript, in a shim DOM. Needs a rendered page, so make
# a throwaway one rather than depending on a ledger existing.
run "page harness (node)" bash -c '
  tmp=$(mktemp -d); trap "rm -rf $tmp" EXIT
  mkdir -p "$tmp/.git"
  LEDGER_ROOT="$tmp" python3 scripts/ledger.py --new ci/smoke >/dev/null
  node scripts/test_page.js "$tmp/.claude/ledgers/ci/smoke/index.html"'

# Every command, against a stubbed editor. Catches a function that is
# called but never defined -- which `node --check` cannot see, and which
# has shipped twice. It builds its own workspace fixture so the picker's
# "this conversation" label is checked rather than assumed.
run "extension smoke (node)" node scripts/test_extension.js

printf '\n'
if [ "$fail" -eq 0 ]; then
  printf '\033[32mall suites passed\033[0m\n'
else
  printf '\033[31msomething failed\033[0m\n'
fi
exit "$fail"
