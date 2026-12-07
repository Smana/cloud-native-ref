#!/usr/bin/env python3
# requires: python3
"""The logs vmalert must load vmlog VMRules from chart release namespaces as well as observability."""
import pathlib
import sys

try:
    import yaml
except ImportError:
    print("SKIP: pyyaml not installed")
    sys.exit(77)

root = pathlib.Path(__file__).resolve().parents[3]
for mode in ("vlsingle", "vlcluster"):
    path = root / f"observability/base/victoria-logs/vmalert-{mode}.yaml"
    doc = yaml.safe_load(path.read_text())
    assert doc["spec"].get("ruleNamespaceSelector") == {}, f"{mode}: vmlog rules must be selected in every namespace"
    assert doc["spec"]["ruleSelector"]["matchLabels"] == {"vmlog": "true"}, f"{mode}: wrong rule selector"
print("PASS: both logs vmalerts select vmlog rules in every namespace")
