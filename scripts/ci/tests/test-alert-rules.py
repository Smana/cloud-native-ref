#!/usr/bin/env python3
# requires: python3 promtool
"""The alerting rules do what their tests say, and the tests bite.

Runs every observability/tests/*.test.yaml, then proves on a copy that the runner sees what CI could
not: an alert silenced by a longer `for`, a selector that matches nothing, and a test that would pass
because it loads or asserts nothing.

Run: python3 scripts/ci/tests/test-alert-rules.py
"""
import os
import pathlib
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("SKIP: pyyaml not installed")
    sys.exit(77)

ROOT = pathlib.Path(__file__).resolve().parents[3]
RUNNER = ROOT / "scripts/ci/alert_rule_tests.py"
DISPATCH = ROOT / "scripts/ci/contract-tests.sh"
fails = []


def run(*args, **env):
    out = subprocess.run([str(a) for a in args], capture_output=True, text=True, env={**os.environ, **env})
    return out.returncode, out.stdout + out.stderr


def expect(name, ok, output):
    print("%s  %s" % ("ok  " if ok else "FAIL", name))
    if not ok:
        fails.append(name)
        print(output)


RULE = """\
apiVersion: operator.victoriametrics.com/v1beta1
kind: VMRule
metadata: {name: metrics-server}
spec:
  groups:
    - name: metrics-server
      rules:
        - alert: MetricsServerUnavailable
          expr: absent(kube_deployment_status_replicas_available{namespace="kube-system",deployment="metrics-server"} > 0)
          for: 5m
          labels: {severity: critical}
          annotations: {summary: no replica, dashboard: "https://grafana.${private_domain_name}/"}
    - name: logs
      type: vlogs
      rules:
        - {alert: Noisy, expr: 'error | stats count() n | filter n:>5'}
"""
TEST = """\
rule_files: [rule.yaml]
group_eval_order: [metrics-server]
evaluation_interval: 1m
tests:
  - interval: 1m
    input_series:
      - {series: 'kube_deployment_status_replicas_available{namespace="kube-system",deployment="metrics-server"}', values: "1x10 0x20"}
    alert_rule_test:
      - {eval_time: 10m, alertname: MetricsServerUnavailable, exp_alerts: []}
      - eval_time: 20m
        alertname: MetricsServerUnavailable
        exp_alerts: [{exp_labels: {severity: critical}}]
"""

code, out = run("python3", RUNNER)
expect("the repository's rules pass their tests", code == 0, out)

with tempfile.TemporaryDirectory() as tmp:
    rule, test, report = (pathlib.Path(tmp, n) for n in ("rule.yaml", "subject.test.yaml", "report.xml"))

    def case(name, want, rule_text=RULE, test_text=TEST, says=""):
        rule.write_text(rule_text)
        test.write_text(test_text)
        code, out = run("python3", RUNNER, test)
        expect(name, (code == 0) == want and says in out, out)

    case("a rule that fires when it should passes", True)
    case("an alert silenced by a longer `for` fails", False, RULE.replace("for: 5m", "for: 24h"), says="FAILED")
    case("a misspelled selector, which fires all the time, fails", False,
         RULE.replace('deployment="metrics-server"', 'deployment="metrics-servr"'), says="FAILED")
    case("a rule file that does not exist fails", False, says="does not exist",
         test_text=TEST.replace("[rule.yaml]", "[gone.yaml]"))
    case("a group that does not exist fails", False, says="no group named",
         test_text=TEST.replace("[metrics-server]\nevaluation", "[renamed]\nevaluation"))
    case("a test that asserts nothing fails", False, says="asserts nothing",
         test_text=TEST.split("    alert_rule_test:")[0])

    # The contract's report: one testcase per file, whichever runner reads it.
    rule.write_text(RULE.replace("for: 5m", "for: 24h"))
    test.write_text(TEST)
    code, out = run(DISPATCH, test, ROOT / "scripts/ci/tests/test-script-paths.sh", AGENT_TEST_REPORT=str(report))
    xml = report.read_text() if report.exists() else ""
    expect("the contract's report holds both runners' files, the red one red",
           code == 1 and xml.count("<testcase ") == 2 and xml.count("<failure/>") == 1
           and "test-script-paths.sh" in xml, out + xml)

print("%d failed" % len(fails))
sys.exit(1 if fails else 0)
