#!/usr/bin/env python3
"""Unit tests for the alerting rules this repository authors: does the alert fire when it should?

validate-vmrules.sh proves that an expression parses. It cannot tell a repaired alert from a
silenced one: raising `for: 5m` to `for: 24h` parses, and stays quiet. A test here states when an
alert must fire and when it must not, and `promtool test rules` replays it.

A test is a promtool unit test file, observability/tests/<subject>.test.yaml:
https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/
Two things differ, because the rules live inside custom resources:

  - `rule_files` names the manifest, relative to the test: a VMRule, or an App claim's
    `alertingRules`. Every rule group found in it is loaded.
  - `group_eval_order`, when set, also selects the groups: the way to leave out a group promtool
    cannot parse (LogsQL, or MetricsQL's dotted metric names).

Annotations are dropped before the test: it checks when an alert fires, not its wording.

Usage: alert_rule_tests.py [TEST...]   every observability/tests/*.test.yaml by default
With AGENT_TEST_REPORT set, writes one JUnit testcase per test file (Maku's test contract).
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from xml.sax.saxutils import quoteattr

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
TESTS = "observability/tests/*.test.yaml"
GROUP_KEYS = {"type"}  # VictoriaMetrics' own, unknown to promtool: see validate-vmrules.sh


def promtool() -> str:
    """$PROMTOOL_BIN, else the version mise.toml pins, else PATH's: validate-vmrules.sh's order."""
    if os.environ.get("PROMTOOL_BIN"):
        return os.environ["PROMTOOL_BIN"]
    if shutil.which("mise"):
        out = subprocess.run(["mise", "which", "-C", str(ROOT), "promtool"], capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    found = shutil.which("promtool")
    if not found:
        sys.exit("error: promtool not found. Fix: mise install (or set PROMTOOL_BIN)")
    return found


def groups_in(node) -> list[dict]:
    """Every rule group under node, wherever the resource keeps its `groups`."""
    if isinstance(node, list):
        return [g for item in node for g in groups_in(item)]
    if not isinstance(node, dict):
        return []
    found = [g for g in node.get("groups") or [] if isinstance(g, dict) and "name" in g and "rules" in g] \
        if isinstance(node.get("groups"), list) else []
    return found + [g for key, value in node.items() if key != "groups" for g in groups_in(value)]


def rules_file(test: pathlib.Path, doc: dict) -> dict:
    """The rule groups the test loads, as a file promtool reads."""
    wanted = doc.get("group_eval_order")
    groups = []
    for name in doc.get("rule_files") or []:
        source = (test.parent / name).resolve()
        if not source.is_file():
            raise ValueError("rule_files: %s does not exist" % name)
        found = groups_in(list(yaml.safe_load_all(source.read_text())))
        if not found:
            raise ValueError("rule_files: %s holds no rule group" % name)
        groups += found
    if wanted:
        missing = sorted(set(wanted) - {g["name"] for g in groups})
        if missing:
            raise ValueError("group_eval_order: no group named %s" % ", ".join(missing))
        groups = [g for g in groups if g["name"] in wanted]
    if not groups:
        raise ValueError("no rule group to test: set rule_files")
    return {"groups": [{**{k: v for k, v in g.items() if k not in GROUP_KEYS},
                        "rules": [{k: v for k, v in r.items() if k != "annotations"} for r in g["rules"]]}
                       for g in groups]}


def run(test: pathlib.Path, tool: str) -> tuple[bool, str]:
    try:
        doc = yaml.safe_load(test.read_text())
        if not isinstance(doc, dict) or not doc.get("tests"):
            raise ValueError("no tests")
        # promtool passes a test that asserts nothing.
        if not all(t.get("alert_rule_test") or t.get("promql_expr_test") for t in doc["tests"]):
            raise ValueError("a test without alert_rule_test or promql_expr_test asserts nothing")
        rules = rules_file(test, doc)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return False, str(exc)
    with tempfile.TemporaryDirectory() as tmp:
        pathlib.Path(tmp, "rules.yaml").write_text(yaml.safe_dump(rules, sort_keys=False))
        pathlib.Path(tmp, "test.yaml").write_text(yaml.safe_dump({**doc, "rule_files": ["rules.yaml"]}, sort_keys=False))
        out = subprocess.run([tool, "test", "rules", "test.yaml"], cwd=tmp, capture_output=True, text=True)
    return out.returncode == 0, (out.stdout + out.stderr).strip()


def main(argv: list[str]) -> int:
    tests = [pathlib.Path(a).resolve() for a in argv] or sorted(ROOT.glob(TESTS))
    if not tests:
        print("error: no test matches %s" % TESTS, file=sys.stderr)  # a wrong path is never a pass
        return 1
    tool, cases, failed = promtool(), [], 0
    for test in tests:
        name = str(test.relative_to(ROOT)) if test.is_relative_to(ROOT) else str(test)
        ok, output = run(test, tool)
        print("%s  %s" % ("PASS" if ok else "FAIL", name))
        if not ok:
            failed += 1
            print("\n".join("      " + line for line in output.splitlines()))
        cases.append("<testcase classname=%s name=%s>%s</testcase>" % (quoteattr(name), quoteattr(name), "" if ok else "<failure/>"))
    print("%d passed, %d failed" % (len(tests) - failed, failed))
    if os.environ.get("AGENT_TEST_REPORT"):
        pathlib.Path(os.environ["AGENT_TEST_REPORT"]).write_text('<testsuite name="alert-rules">%s</testsuite>\n' % "".join(cases))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
