#!/usr/bin/env python3
# requires: python3 helm kustomize
"""Tests for the rendered proof: render-bundle.py with RENDER_ONCE_DIR, proof.py and rendered_proof.py.

Maku may merge an update alone when the report says that only versions changed. So each case changes
one thing in a small repository, renders both sides as the workflow does, and pins that the report
names it, in `changes` or in `unseen`. Nothing is downloaded: the charts are packaged here, into the
cache render-bundle.py reads before it asks a registry.

Run: python3 scripts/ci/tests/flux-schema/test-proof.py
"""
import atexit
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[3]
RENDER = ROOT / "scripts/ci/flux-schema/render-bundle.py"
COMPARE = ROOT / "scripts/ci/rendered_proof.py"
sys.path[:0] = [str(ROOT / "scripts/ci"), str(ROOT / "scripts/ci/flux-schema")]
TMP = pathlib.Path(tempfile.mkdtemp(prefix="test-proof-"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
URL = "https://charts.example.test"
FAILURES = []


def check(name, condition, detail=""):
    print(f"  {'ok  ' if condition else 'FAIL'} {name}{'' if condition else f' -- {detail}'}")
    if not condition:
        FAILURES.append(name)


def chart(version, **files):
    """Package chart demo at version into the cache, with files (name -> template) replaced or added."""
    src = TMP / f"chart-{version}" / "demo"
    templates = {
        "deploy.yaml": "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: {{ .Release.Name }}\n"
                       "  labels: {helm.sh/chart: demo-{{ .Chart.Version }}}\n"
                       "spec:\n  replicas: {{ .Values.replicas }}\n  template:\n    spec:\n      containers:\n"
                       "        - {name: demo, image: 'example/demo:{{ .Chart.Version }}'}\n",
        "random.yaml": "{{ if .Values.random }}\napiVersion: v1\nkind: Secret\nmetadata: {name: random}\n"
                       "stringData: {password: {{ randAlphaNum 12 }}}\n{{ end }}\n",
        "gcp.yaml": "{{ if eq .Values.cloud \"gcp\" }}\napiVersion: v1\nkind: ConfigMap\n"
                    "metadata: {name: only-gcp}\n{{ end }}\n"}
    templates.update({k: v for k, v in files.items() if not k.startswith("crds/")})
    for name, text in {"Chart.yaml": f"apiVersion: v2\nname: demo\nversion: {version}\n",
                       "values.yaml": "replicas: 1\nrandom: false\ncloud: none\n",
                       **{f"templates/{k}": v for k, v in templates.items()},
                       **{k: v for k, v in files.items() if k.startswith("crds/")}}.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(text)
    cache = TMP / "helm/http-charts"
    cache.mkdir(parents=True, exist_ok=True)
    subprocess.run(["helm", "package", str(src), "-d", str(src.parent)], check=True, capture_output=True)
    shutil.copy(src.parent / f"demo-{version}.tgz", cache / f"{re.sub('[^A-Za-z0-9._-]', '_', URL)}_demo_{version}.tgz")


def release(version="1.0.0", name="demo", namespace="one", extra="", chart_extra=""):
    return (f"apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata: {{name: {name}, namespace: {namespace}}}\n"
            f"spec:\n  interval: 1h\n  chart:\n    spec:\n      chart: demo\n      version: '{version}'\n{chart_extra}"
            f"      sourceRef: {{kind: HelmRepository, name: demo, namespace: flux-system}}\n{extra}")


def tree(files):
    """The files of one side: a source and one overlay of aws-0, with files replaced or added."""
    kept = {"flux/sources/helmrepo.yaml":
            "apiVersion: source.toolkit.fluxcd.io/v1\nkind: HelmRepository\n"
            f"metadata: {{name: demo, namespace: flux-system}}\nspec: {{interval: 1h, url: {URL}}}\n",
            "infrastructure/aws-0/release.yaml": release(), **files}
    if "infrastructure/aws-0/kustomization.yaml" not in kept:
        names = sorted(pathlib.PurePath(f).name for f in kept if f.startswith("infrastructure/aws-0/"))
        kept["infrastructure/aws-0/kustomization.yaml"] = kustomization(*names)
    return kept


def kustomization(*names, more=""):
    return f"apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nresources: [{', '.join(names)}]\n{more}"


class Report:
    """What the workflow reports between two trees; ok is False when one of its steps failed."""
    count = 0

    def __init__(self, base, head):
        Report.count += 1
        work = TMP / f"case-{Report.count}"
        (work / "once").mkdir(parents=True)
        self.changes, self.unseen, self.log, self.ok = [], [], "", False
        sides = {"head": tree(head), "base": tree(base)}
        for side, files in sides.items():
            for name, text in files.items():
                (work / side / name).parent.mkdir(parents=True, exist_ok=True)
                (work / side / name).write_text(text)
            env = {**os.environ, "RENDER_ONCE_DIR": str(work / "once"), "HELM_CACHE_HOME": str(TMP / "helm")}
            if self.run([str(RENDER), ".bundle"], cwd=work / side, env=env):
                return
        changed = [n for n in {**sides["base"], **sides["head"]} if sides["base"].get(n) != sides["head"].get(n)]
        (work / "changed").write_text("\0".join(changed))
        out = work / "proof.json"
        if self.run([str(COMPARE), str(work / "base/.bundle"), str(work / "head/.bundle"), "--base", "a" * 40,
                     "--head", "b" * 40, "--changed", str(work / "changed"), "--out", str(out)], cwd=work):
            return
        report = json.loads(out.read_text())
        self.changes, self.unseen, self.ok = report["changes"], report["unseen"], not report["truncated"]
        self.bundle = work / "head/.bundle"

    def run(self, argv, **where):
        result = subprocess.run([sys.executable, *argv], capture_output=True, text=True, **where)
        self.log += result.stdout + result.stderr
        return result.returncode

    def fields(self):
        return {(c["object"].split("/", 1)[-1] if c["object"].count("/") > 3 else c["object"], c.get("field", c["op"]))
                for c in self.changes}

    def versions_only(self):
        return self.ok and bool(self.changes) and not self.unseen and all("from" in c for c in self.changes)

    def names(self, text):
        return any(text in c["object"] for c in self.changes)

    def __repr__(self):
        return f"ok={self.ok} changes={sorted(self.fields())} unseen={self.unseen} log={self.log[-900:]}"


FILE = "infrastructure/aws-0/release.yaml"
UNSEEN = "helm.toolkit.fluxcd.io/v2/HelmRelease/one/demo"
WITH_CRD = {"crds/crd.yaml": "apiVersion: apiextensions.k8s.io/v1\nkind: CustomResourceDefinition\n"
                             "metadata: {name: things.example.test}\nspec: {group: example.test}\n"}
chart("1.0.0")
chart("1.1.0")

print("versions only:")
r = Report({}, {FILE: release("1.1.0")})
check("a bump that changes only versions reads so", r.versions_only(), r)
check("the chart was compared, not only the release", r.names("Deployment/-/demo"), r)
values = "  values: {random: true}\n"
r = Report({"infrastructure/aws-0/other.yaml": release(name="other", extra=values)},
           {FILE: release("1.1.0"), "infrastructure/aws-0/other.yaml": release(name="other", extra=values)})
check("a chart whose inputs did not move is rendered once", r.versions_only(), r)

print("what a chart adds is reported:")
GATED = "{{{{ if {} }}}}\napiVersion: rbac.authorization.k8s.io/v1\nkind: Role\nmetadata: {{name: added}}\n{{{{ end }}}}\n"
HOOK = "apiVersion: batch/v1\nkind: Job\nmetadata:\n  name: added\n  annotations: {{helm.sh/hook: {}}}\n"
for index, (what, files) in enumerate({
        "a hook": {"new.yaml": HOOK.format("pre-upgrade")},
        "a test hook": {"new.yaml": HOOK.format("test")},
        "an object of an install only": {"new.yaml": GATED.format(".Release.IsInstall")},
        "an object of an upgrade only": {"new.yaml": GATED.format(".Release.IsUpgrade")},
        "an object for the clusters' Kubernetes version": {
            "new.yaml": GATED.format('semverCompare ">=1.35-0" .Capabilities.KubeVersion.Version')},
        "an object for an API the clusters serve": {
            "new.yaml": GATED.format('.Capabilities.APIVersions.Has "monitoring.coreos.com/v1"')},
        "a document without a kind": {"new.yaml": "added: true\n"},
}.items()):
    chart(f"2.0.{index}", **files)
    r = Report({}, {FILE: release(f"2.0.{index}")})
    check(what, r.ok and (r.names("added") or r.names("File/-/chart-")), r)
chart("2.1.0", **WITH_CRD)
r = Report({}, {FILE: release("2.1.0")})
check("a CRD of the crds/ folder", r.ok and r.names("things.example.test"), r)

OVERLAY = "infrastructure/{}/release.yaml"
CLOUD = "  values: {cloud: '${cloud}'}\n"


def moves(what, old, new, base, head):
    """old and new gate one object in two versions of the chart: base and head hold both sides' files."""
    a, b = (f"2.2.{len(MOVES)}", f"2.3.{len(MOVES)}")
    MOVES.append(what)
    chart(a, **{"new.yaml": GATED.format(old)})
    chart(b, **{"new.yaml": GATED.format(new)})
    r = Report(base(a), head(b))
    check(f"an object that moves: {what}", r.ok and [c["op"] for c in r.changes if "/added" in c["object"]] == ["removed", "added"], r)


MOVES = []
gcp_overlay = {"infrastructure/gcp-0/kustomization.yaml": kustomization("release.yaml")}
OTHER = "infrastructure/aws-0/other.yaml"
moves("from an install to an upgrade", ".Release.IsInstall", ".Release.IsUpgrade",
      lambda v: {FILE: release(v)}, lambda v: {FILE: release(v)})
for a, b in (("aws", "gcp"), ("gcp", "aws")):
    sides = lambda v: {**gcp_overlay, FILE: release(v, extra=CLOUD), OVERLAY.format("gcp-0"): release(v, extra=CLOUD)}  # noqa: E731
    moves(f"from {a}-0 to {b}-0", f'eq .Values.cloud "{a}"', f'eq .Values.cloud "{b}"', sides, sides)
sides = lambda v: {FILE: release(v), OTHER: release(v, name="other")}  # noqa: E731
moves("from one release of the chart to another", 'eq .Release.Name "demo"', 'eq .Release.Name "other"', sides, sides)

print("a version range answers as on the clusters, whose versions have a suffix:")
VERSION = ".Capabilities.KubeVersion.Version"
for index, (what, files) in enumerate({
        "a version in a variable": {"new.yaml": f"{{{{ $v := {VERSION} }}}}\n" + GATED.format('not (semverCompare ">=1.30" $v)')},
        "a version in a helper": {"_h.tpl": f'{{{{ define "v" }}}}{{{{ {VERSION} }}}}{{{{ end }}}}',
                                  "new.yaml": GATED.format('not (semverCompare ">=1.30" (include "v" .))')},
        "a range that is put together": {"new.yaml": GATED.format(f'not (semverCompare (printf ">=%s" "1.30") {VERSION})')},
        "two ranges, one with -0": {"new.yaml": GATED.format(f'not (semverCompare ">=1.30 || <1.0-0" {VERSION})')},
        "a hyphen range": {"new.yaml": GATED.format(f'not (semverCompare "1.30 - 1.40" {VERSION})')},
}.items()):
    chart(f"2.6.{index}", **files)
    r = Report({}, {FILE: release(f"2.6.{index}")})
    check(what, r.ok and r.names("Role/-/added"), r)

print("a chart that reads the cluster is unseen:")
READS = '# {{ lookup "v1" "Secret" "a" "b" }}\n'
for index, (what, files) in enumerate({
        "lookup": {"new.yaml": READS},
        "lookup in a subchart": {"../charts/sub/Chart.yaml": "apiVersion: v2\nname: sub\nversion: 1.0.0\n",
                                 "../charts/sub/templates/a.yaml": READS},
        "an API nobody declared": {"new.yaml": GATED.format('.Capabilities.APIVersions.Has "a.io/v1"')},
        "a removed built-in, which helm says is there": {"new.yaml": GATED.format('not (.Capabilities.APIVersions.Has "policy/v1beta1")')},
        "a kind, which helm says is not": {"new.yaml": GATED.format('.Capabilities.APIVersions.Has "batch/v1/CronJob"')},
        "the provider": {"new.yaml": GATED.format('contains "eks" .Capabilities.KubeVersion.GitVersion')},
}.items()):
    chart(f"2.4.{index}", **files)
    for side, r in (("head", Report({}, {FILE: release(f"2.4.{index}")})), ("base", Report({FILE: release(f"2.4.{index}")}, {FILE: release()}))):
        check(f"{what}, on the {side}", r.ok and UNSEEN in r.unseen and "depends on the cluster" in r.log, r)
r = Report({}, {FILE: release("1.1.0", extra="""  values: {tpl: '{{ lookup "v1" "Secret" "a" "b" }}'}\n""")})
check("lookup in the release's own values", r.ok and UNSEEN in r.unseen, r)
FK_IN_CHART = ("apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata: {name: k, namespace: flux-system}\n"
               "spec: {path: ./infrastructure/aws-0, sourceRef: {kind: GitRepository, name: x}, patches: [{patch: x}]}\n")
for index in range(2):
    chart(f"2.5.{index}", **{"flux.yaml": FK_IN_CHART})
r = Report({FILE: release("2.5.0")}, {FILE: release("2.5.1")})
check("unseen: a Flux Kustomization that a chart creates may patch every release", r.ok and UNSEEN in r.unseen, r)

SPEC = '{"path": "./infrastructure/aws-0", "sourceRef": {"kind": "GitRepository", "name": "x"}, "patches": [{"patch": "x"}]}'
FLUX_META = '"metadata": {"name": "k", "namespace": "flux-system"}'
for index, (what, text) in enumerate({
        "JSON": f'{{"apiVersion": "kustomize.toolkit.fluxcd.io/v1", "kind": "Kustomization", {FLUX_META}, "spec": {SPEC}}}\n',
        "a quoted kind": f'"apiVersion": kustomize.toolkit.fluxcd.io/v1\n"kind": Kustomization\n{FLUX_META}\nspec: {SPEC}\n',
        "an item of a List": "apiVersion: v1\nkind: List\nitems:\n- kind: Kustomization\n  apiVersion: kustomize.toolkit.fluxcd.io/v1\n"
                             f"  {FLUX_META}\n  spec: {SPEC}\n",
        # A release of demo's own name, which nothing renders.
        "a HelmRelease in JSON": '{"apiVersion": "helm.toolkit.fluxcd.io/v2", "kind": "HelmRelease", '
                                 '"metadata": {"name": "demo", "namespace": "one"}, "spec": {}}\n',
}.items()):
    for minor in (7, 8):
        chart(f"2.{minor}.{index}", **{"flux.yaml": text})
    r = Report({FILE: release(f"2.7.{index}")}, {FILE: release(f"2.8.{index}")})
    check(f"unseen: created by a chart as {what}", r.ok and UNSEEN in r.unseen, r)

print("a chart that cannot be read proves nothing:")
chart("3.0.0", **{"new.yaml": '{{ fail "no" }}\n'})
r = Report({}, {FILE: release("3.0.0")})
check("a chart that fails to render fails the job", not r.ok and "FAIL HelmRelease/one/demo" in r.log, r)
chart("3.0.1", **{"new.yaml": "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: a}\ndata: {a: '1', a: '2'}\n"})
r = Report({}, {FILE: release("3.0.1")})
check("a key twice in a chart's output fails the job", not r.ok and "DuplicateKey" in r.log, r)
r = Report({}, {FILE: release("1.1.0") + "  timeout: 1m\n  timeout: 2m\n"})
check("a key twice in a source file fails the job", not r.ok, r)

print("values:")
CM = "apiVersion: v1\nkind: ConfigMap\nmetadata: {{name: values, namespace: one}}\ndata:\n  values.yaml: |\n    {}\n"
FROM = "  valuesFrom: [{{kind: {}, name: values{}}}]\n"
cm = "infrastructure/aws-0/values.yaml"


def bump(extra, both):
    return Report({FILE: release(extra=extra), **both}, {FILE: release("1.1.0", extra=extra), **both})


r = bump(FROM.format("ConfigMap", ""), {cm: CM.format("replicas: 7")})
check("a ConfigMap of the overlay is applied", r.versions_only() and "replicas: 7" in "".join(
    p.read_text() for p in r.bundle.glob("chart-*")), r)
for what, extra, both in (
        ("a Secret", FROM.format("Secret", ""), {}),
        ("an optional ConfigMap that is absent", FROM.format("ConfigMap", ", optional: true"), {}),
        ("a targetPath", FROM.format("ConfigMap", ", targetPath: a, valuesKey: values.yaml"), {cm: CM.format("replicas: 7")}),
        ("a key twice in a ConfigMap's values", FROM.format("ConfigMap", ""), {cm: CM.format("{replicas: 7, replicas: 8}")}),
        ("a substitution no fixture resolves, in values", "  values: {cloud: '${nobody_sets_this}'}\n", {}),
        ("one with a default", "  values: {cloud: '${cloud:=aws}'}\n", {}),
        ("one in a ConfigMap", FROM.format("ConfigMap", ""), {cm: CM.format("cloud: ${nobody_sets_this}")}),
        ("preserveValues", "  upgrade: {preserveValues: true}\n", {}),
        ("a field this does not know", "  commonMetadata: {labels: {a: b}}\n", {}),
        ("a post-renderer it does not apply",
         "  postRenderers: [{kustomize: {patchesJson6902: [{target: {kind: Deployment, name: demo}, patch: []}]}}]\n", {})):
    r = bump(extra, both)
    check(f"unseen: {what}", r.ok and UNSEEN in r.unseen, r)
gcp = {"infrastructure/gcp-0/kustomization.yaml": kustomization("release.yaml"),
       "infrastructure/aws-0/kustomization.yaml": kustomization("a.yaml"), "infrastructure/aws-0/a.yaml": CM.format("a: b")}
r = Report({}, {**gcp, "infrastructure/gcp-0/release.yaml": release(extra="  values: {cloud: '${cloud}'}\n")})
check("a substitution is applied before helm runs, with the cluster's value", r.ok and r.names("only-gcp"), r)

print("charts:")
r = Report({FILE: release("1.0.0", chart_extra="      valuesFiles: [prod.yaml]\n")},
           {FILE: release("1.1.0", chart_extra="      valuesFiles: [prod.yaml]\n")})
check("unseen: valuesFiles, which are not read", r.ok and UNSEEN in r.unseen, r)
r = Report({}, {FILE: release("1.1.0", extra="  releaseName: short\n  targetNamespace: two\n")})
check("releaseName and targetNamespace reach helm", r.ok and r.names("Deployment/-/short"), r)
chart("4.0.0", **{"cm.yaml": "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c}\ndata: {a: old}\n"})
chart("4.1.0", **{"cm.yaml": "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c}\ndata: {a: new}\n"})
hide = ("  postRenderers:\n    - kustomize:\n        patches:\n          - target: {kind: ConfigMap, name: c}\n"
        "            patch: |\n              - {op: replace, path: /data/a, value: fixed}\n")
r = Report({FILE: release("4.0.0", extra=hide)}, {FILE: release("4.1.0", extra=hide)})
check("what a post-renderer hides is still reported", r.ok and r.names("ConfigMap/-/c"), r)

print("names:")
two = {"infrastructure/aws-0/two.yaml": release(namespace="two", extra=FROM.format("Secret", ""))}
r = Report(two, {FILE: release("1.1.0"), "infrastructure/aws-0/two.yaml": release("1.1.0", namespace="two", extra=FROM.format("Secret", ""))})
check("one name in two namespaces: only the one left out is unseen",
      r.ok and UNSEEN not in r.unseen and "helm.toolkit.fluxcd.io/v2/HelmRelease/two/demo" in r.unseen, r)
bare = release("{}").replace(", namespace: one", "")
ns = kustomization("release.yaml", more="namespace: one\n")
r = Report({FILE: bare.replace("{}", "1.0.0"), "infrastructure/aws-0/kustomization.yaml": ns},
           {FILE: bare.replace("{}", "1.1.0"), "infrastructure/aws-0/kustomization.yaml": ns})
check("a source file that leaves the namespace to its Kustomization is seen", r.versions_only(), r)
r = Report({"infrastructure/gcp-0/kustomization.yaml": kustomization("r.yaml"), "infrastructure/gcp-0/r.yaml": release(extra=FROM.format("Secret", ""))},
           {"infrastructure/gcp-0/kustomization.yaml": kustomization("r.yaml"),
            "infrastructure/gcp-0/r.yaml": release(extra=FROM.format("Secret", "")), FILE: release("1.1.0")})
check("unseen: one release name left out on one cluster only", r.ok and UNSEEN in r.unseen, r)

mirrored = {"infrastructure/gcp-0/kustomization.yaml": kustomization("release.yaml")}
r = Report({**mirrored, FILE: release(extra=FROM.format("Secret", "")), OVERLAY.format("gcp-0"): release()},
           {**mirrored, FILE: release(extra=FROM.format("Secret", "")), OVERLAY.format("gcp-0"): release("1.1.0")})
check("unseen: the same with gcp-0 seen and aws-0 left out", r.ok and UNSEEN in r.unseen, r)

print("files:")
listed = {"infrastructure/aws-0/kustomization.yaml": kustomization("release.yaml")}
variant = "infrastructure/aws-0/variant.yaml"
r = Report({**listed, variant: release("1.0.0")}, {**listed, variant: release("1.1.0")})
check("unseen: a release file no Kustomization lists", r.ok and r.unseen == [f"file/File/-/{variant.replace('/', '%2F')}"], r)
r = Report({"mise.toml": "helm = 1\n"}, {"mise.toml": "helm = 2\n"})
check("unseen: a file outside the manifests", r.ok and r.unseen == ["file/File/-/mise.toml"], r)

print("Flux Kustomizations:")
FK = ("apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata: {{name: k, namespace: flux-system}}\n"
      "spec:\n  interval: 1h\n  prune: true\n  path: {}\n  sourceRef: {{kind: GitRepository, name: flux-system}}\n  {}\n")
fk = "clusters/aws-0/k.yaml"
for what, more, seen in (
        ("no patch", "wait: true", True),
        ("a patch of a HelmRelease", "patches: [{target: {kind: HelmRelease}, patch: x}]", False),
        ("a patch without a target", "patches: [{patch: x}]", False),
        ("a patch of its HelmRepository", "patches: [{target: {kind: HelmRepository}, patch: x}]", False),
        ("a patch of a Deployment", "patches: [{target: {kind: Deployment}, patch: x}]", True),
        ("a targetNamespace", "targetNamespace: other", False),
        ("an inline substitution", "postBuild: {substitute: {cloud: gcp}}", False)):
    both = {fk: FK.format("./infrastructure/aws-0", more)}
    r = Report(both, {**both, FILE: release("1.1.0")})
    check(f"{'seen' if seen else 'unseen'}: {what}", r.ok and (UNSEEN in r.unseen) != seen, r)
both = {fk: FK.format("./elsewhere", "targetNamespace: other")}
check("a Kustomization of another repository's path changes no release here",
      Report(both, {**both, FILE: release("1.1.0")}).versions_only())

print("sources and their versions:")
import proof  # noqa: E402 - beside the script under test


def oci(ref, name="c", **spec):
    return {"kind": "OCIRepository", "metadata": {"name": name, "namespace": "one"}, "spec": {"url": "oci://r/c", "ref": ref, **spec}}


def flux(name, **spec):
    return {"kind": "HelmRelease", "metadata": {"name": name, "namespace": "one"},
            "spec": {"chartRef": {"kind": "OCIRepository", "name": "c"}, **spec}}


def reads(template, path="demo/templates/a.yaml"):
    return proof.cluster_reads([(path, template)])


KUBE = ".Capabilities.KubeVersion"
TEXT = "the text of the Kubernetes version"
for template, want in (
        ('{{ if not (lookup "v1" "Secret" "a" "b") }}', "lookup"),
        ("{{ with .Release }}{{ .Revision }}{{ end }}", ".Release.Revision"),
        ("{{ .Capabilities | toString }}", ".Release or .Capabilities as a whole"),
        ("{{ .Capabilities.APIVersions.Has .Values.api }}", "an API that is not written out"),
        ("{{ .Capabilities.APIVersions.Has `a.io/v1` }}", "the API a.io/v1"),
        ('{{ has "a.io/v1" .Capabilities.APIVersions }}', "the API a.io/v1"),
        (f'{{{{ regexMatch "-(eks|gke)" {KUBE}.Version }}}}', TEXT),
        (f'{{{{ hasSuffix "x" {KUBE}.Version }}}}', TEXT),
        (f"{{{{ (semver {KUBE}.Version).Prerelease }}}}", TEXT),
        (f"{{{{ $v := {KUBE}.GitVersion }}}}", TEXT),
        (f'{{{{ $v := {KUBE}.Version }}}}{{{{ contains "gke" $v }}}}', TEXT),
        ("{{ .Capabilities.HelmVersion.Version }}", "the version of helm"),
        ("{{ lookup", "a template that cannot be read"),
        (f'{{{{ semverCompare ">=1.30-0" {KUBE}.GitVersion }}}}', None),
        ('{{ .Capabilities.APIVersions.Has "policy/v1" }}{{ .Capabilities.APIVersions.Has "security.openshift.io/v1" }}', None),
        ('{{ has "monitoring.coreos.com/v1/ServiceMonitor" .Capabilities.APIVersions }}', None),
        ("{{/* lookup, .Release.Revision */}}\nlookup: {{ .Release.Name }}", None)):
    check(f"{'read' if want is None else want}: {template}", reads(template) == ([want] if want else []), reads(template))
check("no name of an API in the values reaches the log",
      reads('{{ .Capabilities.APIVersions.Has "hunter2/v1" }}', getattr(proof, "VALUES", "")) == ["an API that is not written out"])

for what, docs, seen in (
        ("a digest", [oci({"digest": "sha256:ab", "tag": "x"})], True),
        ("an exact tag", [oci({"tag": "1.0.0"})], True),
        ("a floating tag", [oci({"tag": "latest"})], False),
        ("a range", [oci({"semver": ">=1.0.0"})], False),
        ("a tag and a semver, of which Flux takes the second", [oci({"tag": "1.0.0", "semver": "1.0.1"})], False),
        ("one source patched per cluster", [oci({"tag": "1.0.0"}), oci({"tag": "1.0.1"})], False),
        ("the same source twice, but for suspend", [oci({"tag": "1.0.0"}), oci({"tag": "1.0.0"}, suspend=True)], True),
        ("a source of another namespace only", [], False)):
    why = proof.why_not_rendered(flux("a"), proof.Sources(docs), {}, False)
    check(f"{'seen' if seen else 'left out'}: {what}", (why is None) == seen, why)
for version, seen in (("1.2.3", True), ("v1.2.3", True), ("1.2.x", False), ("1.2", False), ("*", False), (None, False)):
    spec = {"chart": {"spec": {"chart": "c", "version": version, "sourceRef": {"kind": "HelmRepository", "name": "h"}}}}
    helm_repo = {"kind": "HelmRepository", "metadata": {"name": "h", "namespace": "one"}, "spec": {"url": "https://r"}}
    why = proof.why_not_rendered({**flux("a"), "spec": spec}, proof.Sources([helm_repo]), {}, False)
    check(f"{'seen' if seen else 'left out'}: chart version {version}", (why is None) == seen, why)
check("left out: a value replaced for the render",
      proof.why_not_rendered(flux("a"), proof.Sources([oci({"tag": "1.0.0"})]), {}, True) is not None)

for what, more, listed_names in (
        ("two releases of one source", [], {"-/a", "-/b", "one/a", "one/b"}),
        ("its source also feeds a Flux Kustomization",
         [{"kind": "Kustomization", "metadata": {"name": "k", "namespace": "one"}, "spec": {"sourceRef": {"kind": "OCIRepository", "name": "c"}}}],
         set())):
    out = pathlib.Path(tempfile.mkdtemp(dir=TMP))
    a, b = flux("a"), flux("b")
    proof.list_rendered(out, [(a, None), (b, None)], [a, b, *more])
    check(f"listed: {what}", set((out / "rendered.txt").read_text().split()) == listed_names, (out / "rendered.txt").read_text())
out = pathlib.Path(tempfile.mkdtemp(dir=TMP))
proof.list_rendered(out, [(a, None), (b, "left out")], [a, b])
check("a source shared with a release left out lists neither", (out / "rendered.txt").read_text() == "")

print("the workflow:")
steps = yaml.safe_load((ROOT / ".github/workflows/rendered-proof.yaml").read_text())["jobs"]["proof"]["steps"]
check("nothing is cached between two runs", not any("actions/cache" in s.get("uses", "") for s in steps)
      and all(s.get("with", {}).get("cache") is False for s in steps if "mise-action" in s.get("uses", "")))
check("pyyaml is pinned", any("pyyaml==6.0.3" in s.get("run", "") for s in steps))

print("the renderer itself:")
versions = {re.search(r'variable "(?:kubernetes_version|cluster_version|min_master_version)".*?default\s*=\s*"([\d.]+)"', f.read_text(), re.S)
            for f in (ROOT / "opentofu/aws/eks/init/variables.tf", ROOT / "opentofu/gcp/gke/init/variables.tf")}
found = {m.group(1) for m in versions if m}
check("proof.KUBE_VERSION is what both clusters run", found == {proof.KUBE_VERSION.removesuffix(".0-0")} and None not in versions,
      f"{found} {proof.KUBE_VERSION}")
work = TMP / "plain"
for name, text in tree({}).items():
    (work / name).parent.mkdir(parents=True, exist_ok=True)
    (work / name).write_text(text)
env = {k: v for k, v in os.environ.items() if k != "RENDER_ONCE_DIR"} | {"HELM_CACHE_HOME": str(TMP / "helm")}
subprocess.run([sys.executable, str(RENDER), ".bundle"], cwd=work, env=env, check=True, capture_output=True)
check("without RENDER_ONCE_DIR the bundle is what it was", sorted(p.name for p in (work / ".bundle").iterdir()) == [
    "chart-infrastructure-aws-0-one-demo.yaml", "overlay-infrastructure-aws-0.yaml", "standalone-flux-sources-helmrepo.yaml"])
again = subprocess.run([sys.executable, str(RENDER), ".bundle"], cwd=work, env={**env, "RENDER_ONCE_DIR": str(TMP)},
                       capture_output=True, text=True)
check("a directory that holds an earlier render is refused", again.returncode == 1 and "not empty" in again.stderr)

print()
if FAILURES:
    print(f"FAIL: {len(FAILURES)} case(s): {', '.join(FAILURES)}", file=sys.stderr)
    sys.exit(1)
print("==> all cases passed")
