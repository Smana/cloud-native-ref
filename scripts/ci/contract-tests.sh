#!/usr/bin/env bash
# The runner of .github/agent-checks.yaml's `tests`: hands each selected file to the runner that reads
# it, an alert rule test to alert_rule_tests.py and a script suite to tests/run.sh, then joins their
# JUnit reports into $AGENT_TEST_REPORT.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

rules=() suites=()
for f in "$@"; do
  case "$f" in
    *.test.yaml) rules+=("$f") ;;
    *) suites+=("$f") ;;
  esac
done
if [ "$#" -eq 0 ]; then echo "usage: contract-tests.sh TEST..." >&2; exit 2; fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
rc=0
if [ "${#rules[@]}" -gt 0 ]; then
  AGENT_TEST_REPORT="$tmp/rules.xml" python3 "$HERE/alert_rule_tests.py" "${rules[@]}" || rc=1
fi
if [ "${#suites[@]}" -gt 0 ]; then
  AGENT_TEST_REPORT="$tmp/suites.xml" "$HERE/tests/run.sh" "${suites[@]}" || rc=1
fi

# A runner that died wrote no report. Then neither does this: a crash is not a red test.
for part in ${rules:+rules} ${suites:+suites}; do
  [ -s "$tmp/$part.xml" ] || { echo "error: the $part runner wrote no report" >&2; exit 1; }
done
if [ -n "${AGENT_TEST_REPORT:-}" ]; then
  { echo '<testsuites>'; cat "$tmp"/*.xml; echo '</testsuites>'; } > "$AGENT_TEST_REPORT"
fi
exit "$rc"
