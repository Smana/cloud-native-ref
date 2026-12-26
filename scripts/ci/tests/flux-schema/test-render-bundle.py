#!/usr/bin/env python3
# requires: python3 helm
"""Tests for render-bundle.py's `spec.valuesFrom` resolution.

The second test harness in scripts/ci/flux-schema/, and it exists for the same
reason as the first: `resolve_values` is what stands between the repo and a
SILENT skip.

Until 2026-09-12 the renderer read `spec.values` and nothing else, so six
HelmReleases -- vlsingle, vlcluster, vmsingle, vmcluster, harbor, flux-operator
-- were rendered with chart DEFAULTS and passed both gates. Nothing failed,
because a value the bundle never saw cannot be invalid. A regression here would
not break the build; it would quietly shrink what the build checks, which is the
one failure mode no gate downstream can report.

So these cases pin behaviour, and they pin the LOUD-FAILURE contract with it:
a missing values source is an error, an `optional` one is a note on stderr, and
a Secret -- unresolvable by construction -- is named on every run rather than
skipped. A `resolve_values` that returned `{}` and swallowed its notes would
still render every chart, still pass every gate, and undo the whole fix.

Run: python3 scripts/ci/tests/flux-schema/test-render-bundle.py
"""
import contextlib
import importlib.util
import io
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SUBJECT_DIR = HERE.parent.parent / "flux-schema"
# render-bundle.py imports yamlcompat from beside it.
sys.path.insert(0, str(SUBJECT_DIR))
spec = importlib.util.spec_from_file_location("render_bundle", SUBJECT_DIR / "render-bundle.py")
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)

FAILURES = []


def check(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}{(' -- ' + detail) if detail else ''}")
        FAILURES.append(name)


def configmap(name, data, namespace="observability"):
    return {"kind": "ConfigMap", "metadata": {"name": name, "namespace": namespace}, "data": data}


def secret(name, namespace="observability"):
    # stringData/data deliberately absent: a Secret's keys are written by an
    # ExternalSecret at runtime, so the committed manifest has none. That is the
    # state resolve_values has to cope with.
    return {"kind": "Secret", "metadata": {"name": name, "namespace": namespace}}


def resolve(spec_dict, objects, cluster=None):
    """Call under test, with stderr captured. Returns (values, error, notes)."""
    index = rb.index_values_objects((doc, "observability") for doc in objects)
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        values, error = rb.resolve_values(
            spec_dict, "observability", "release", index, cluster, "test-stem"
        )
    return values, error, buf.getvalue()


# --- valuesKey: the default, and an override ----------------------------------

print("valuesKey:")

values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"values.yaml": "alpha: 1\n"})],
)
check("defaults to values.yaml", error is None and values == {"alpha": 1}, f"{error!r} {values!r}")

values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm", "valuesKey": "custom.yaml"}]},
    [configmap("cm", {"values.yaml": "alpha: 1\n", "custom.yaml": "beta: 2\n"})],
)
check("an explicit valuesKey wins", error is None and values == {"beta": 2}, f"{error!r} {values!r}")

# The default is a real default, not "whatever single key is present": a
# ConfigMap without values.yaml is an error, never a lucky guess at its one key.
values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"other.yaml": "alpha: 1\n"})],
)
check("no values.yaml key is an error, not a fallback", error is not None, f"{error!r}")


# --- Precedence: valuesFrom in list order, then spec.values on top -------------

print("precedence:")

values, error, _ = resolve(
    {
        "valuesFrom": [{"kind": "ConfigMap", "name": "cm"}],
        "values": {"shared": "from-spec-values", "only-inline": True},
    },
    [configmap("cm", {"values.yaml": "shared: from-configmap\nonly-cm: true\n"})],
)
check(
    "spec.values wins over valuesFrom",
    error is None and values.get("shared") == "from-spec-values",
    f"{values!r}",
)
check(
    "keys unique to each side both survive",
    values.get("only-cm") is True and values.get("only-inline") is True,
    f"{values!r}",
)

values, error, _ = resolve(
    {
        "valuesFrom": [
            {"kind": "ConfigMap", "name": "first"},
            {"kind": "ConfigMap", "name": "second"},
        ]
    },
    [
        configmap("first", {"values.yaml": "shared: first\na: 1\n"}),
        configmap("second", {"values.yaml": "shared: second\nb: 2\n"}),
    ],
)
check(
    "later valuesFrom entries win over earlier ones",
    error is None and values == {"shared": "second", "a": 1, "b": 2},
    f"{values!r}",
)

# Helm/Flux semantics, and the same deep_merge the renderer already used for
# CHART_RENDER_OVERRIDES: maps merge key-wise, lists are REPLACED wholesale.
values, error, _ = resolve(
    {"values": {"nested": {"b": 2}, "list": ["inline"]}},
    [],
)
check("spec.values alone still works", error is None and values["nested"] == {"b": 2}, f"{values!r}")

values, error, _ = resolve(
    {
        "valuesFrom": [{"kind": "ConfigMap", "name": "cm"}],
        "values": {"nested": {"b": 2}, "list": ["inline"]},
    },
    [configmap("cm", {"values.yaml": "nested:\n  a: 1\nlist:\n  - from-cm\n  - second\n"})],
)
check(
    "maps deep-merge across the two sources",
    error is None and values["nested"] == {"a": 1, "b": 2},
    f"{values!r}",
)
check("lists are replaced, not concatenated", values["list"] == ["inline"], f"{values!r}")


# --- targetPath ---------------------------------------------------------------
# No ConfigMap entry in the repo uses this today (all three that do name
# Secrets, which cannot be resolved), so these cases are the only thing holding
# the path honest.

print("targetPath:")

values, error, _ = resolve(
    {
        "valuesFrom": [
            {
                "kind": "ConfigMap",
                "name": "cm",
                "valuesKey": "clientID",
                "targetPath": "web.config.auth.clientID",
            }
        ]
    },
    [configmap("cm", {"clientID": "abc123"})],
)
check(
    "places the raw value at a dotted path",
    error is None and values == {"web": {"config": {"auth": {"clientID": "abc123"}}}},
    f"{error!r} {values!r}",
)

values, error, _ = resolve(
    {
        "valuesFrom": [
            {"kind": "ConfigMap", "name": "cm", "valuesKey": "k", "targetPath": r"a.b\.c.d"}
        ]
    },
    [configmap("cm", {"k": "x"})],
)
check(
    r"an escaped \. is one key, not a separator",
    error is None and values == {"a": {"b.c": {"d": "x"}}},
    f"{values!r}",
)

# helm's strvals never coerces a targetPath value, so "true" stays a string.
# Getting this wrong would silently flip a chart's boolean.
values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm", "valuesKey": "k", "targetPath": "flag"}]},
    [configmap("cm", {"k": "true"})],
)
check("the value stays a string, never coerced", values == {"flag": "true"}, f"{values!r}")


# --- optional: present vs absent object, present vs absent key ----------------

print("optional:")

values, error, notes = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "missing"}]},
    [],
)
check("a missing ConfigMap is an ERROR when not optional", error is not None, f"{error!r}")

values, error, notes = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "missing", "optional": True}], "values": {"a": 1}},
    [],
)
check(
    "a missing ConfigMap is skipped when optional",
    error is None and values == {"a": 1},
    f"{error!r} {values!r}",
)
check("...and says so on stderr", "missing" in notes and "optional" in notes, repr(notes))

values, error, notes = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm", "valuesKey": "absent.yaml"}]},
    [configmap("cm", {"values.yaml": "a: 1\n"})],
)
check("a missing KEY is an ERROR when not optional", error is not None, f"{error!r}")

values, error, notes = resolve(
    {
        "valuesFrom": [
            {"kind": "ConfigMap", "name": "cm", "valuesKey": "absent.yaml", "optional": True}
        ]
    },
    [configmap("cm", {"values.yaml": "a: 1\n"})],
)
check("a missing KEY is skipped when optional", error is None and values == {}, f"{error!r}")
check("...and says so on stderr", "absent.yaml" in notes, repr(notes))


# --- Secrets are named, never silently skipped --------------------------------

print("Secrets:")

values, error, notes = resolve(
    {
        "valuesFrom": [
            {
                "kind": "Secret",
                "name": "flux-ui-oidc",
                "valuesKey": "clientID",
                "targetPath": "web.config.auth.clientID",
            }
        ],
        "values": {"a": 1},
    },
    [secret("flux-ui-oidc")],
)
check(
    "a Secret reference is not an error -- the release is fine, the bundle is smaller",
    error is None and values == {"a": 1},
    f"{error!r} {values!r}",
)
check("the note names the release", "HelmRelease/observability/release" in notes, repr(notes))
check("the note names the Secret and key", "flux-ui-oidc" in notes and "clientID" in notes, repr(notes))
check("the note says it was NOT resolved", "NOT RESOLVED" in notes, repr(notes))
check(
    "a Secret that happens to exist in the repo is STILL not resolved",
    # Guard against someone "fixing" this by reading committed stringData: a
    # Secret with a literal value in git would be a different bug.
    error is None and "web" not in values,
    f"{values!r}",
)


# --- Substitution happens before parsing --------------------------------------

print("substitution:")

values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"values.yaml": "name: ${cluster_name}\n"})],
)
check(
    "a ${var} is substituted, not passed through to helm",
    error is None and values == {"name": rb.FIXTURE_VARS["cluster_name"]},
    f"{values!r}",
)

# Compared against substitute() itself rather than a hardcoded region, so this
# cannot rot when CLUSTER_FIXTURE_VARS changes.
aws, _, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"values.yaml": "region: ${region}\n"})],
    cluster="aws-0",
)
gcp, _, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"values.yaml": "region: ${region}\n"})],
    cluster="gcp-0",
)
check(
    "per-cluster overrides apply",
    aws["region"] == rb.substitute("${region}", "aws-0")
    and gcp["region"] == rb.substitute("${region}", "gcp-0"),
    f"{aws!r} {gcp!r}",
)
check("and the two clusters actually differ", aws["region"] != gcp["region"], f"{aws!r} {gcp!r}")

values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"values.yaml": "dashboard: $${escaped}\n"})],
)
check(
    "Flux's $${...} escape survives",
    error is None and values == {"dashboard": "$${escaped}"},
    f"{values!r}",
)


# --- Content that is not a values mapping -------------------------------------

print("malformed content:")

values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"values.yaml": "- just\n- a\n- list\n"})],
)
check("a non-mapping document is an error", error is not None, f"{error!r}")

values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}], "values": {"a": 1}},
    [configmap("cm", {"values.yaml": "\n"})],
)
check(
    "an empty document contributes nothing, without erroring",
    error is None and values == {"a": 1},
    f"{error!r} {values!r}",
)

values, error, _ = resolve(
    {"valuesFrom": [{"kind": "ConfigMap", "name": "cm"}]},
    [configmap("cm", {"values.yaml": "a: [unterminated\n"})],
)
check("unparseable YAML is an error", error is not None, f"{error!r}")


# --- The index keys on kind as well as name -----------------------------------

print("index:")

index = rb.index_values_objects(
    [(configmap("shared", {"values.yaml": "a: 1\n"}), "ns"), (secret("shared"), "ns")]
)
check(
    "a ConfigMap and a Secret may share a name",
    index.get(("ns", "ConfigMap", "shared"), {}).get("kind") == "ConfigMap"
    and ("ns", "Secret", "shared") in index,
    f"{sorted(index)!r}",
)
check(
    "namespace is part of the key",
    ("other-ns", "ConfigMap", "shared") not in index,
    f"{sorted(index)!r}",
)
check(
    "kinds that cannot be a values source are not indexed",
    rb.index_values_objects([({"kind": "Deployment", "metadata": {"name": "x"}}, "ns")]) == {},
)


# --- The repo's own wiring still resolves -------------------------------------
# Guards the contract end-to-end: these five are the entries the fix exists for, and
# a rename on either side must fail here rather than quietly shrink the bundle. The
# fifth is runlore's -- a sibling base ConfigMap plus the agent-platform umbrella's
# OPTIONAL cross-directory one, whose envFrom replacement is pinned in both states
# below (TW7).

print("real HelmReleases:")

import yaml  # noqa: E402 - after the module load above, deliberately

# Anchored on the module's own REPO_ROOT, not the working directory: CI runs
# this from the repo root, but a developer running it from scripts/ would
# otherwise get "found 0" and a confusing failure rather than a real result.
real = []
for path in sorted((rb.REPO_ROOT / "observability" / "base").rglob("*.yaml")):
    try:
        docs = [d for d in yaml.safe_load_all(path.read_text()) if isinstance(d, dict)]
    except yaml.YAMLError:
        continue
    for doc in docs:
        if doc.get("kind") == "HelmRelease" and (doc.get("spec") or {}).get("valuesFrom"):
            real.append((path, doc))

check("found the observability HelmReleases that use valuesFrom", len(real) == 5, f"got {len(real)}")

for path, doc in real:
    objects = []
    for sibling in sorted(path.parent.glob("*.yaml")):
        try:
            objects += [d for d in yaml.safe_load_all(sibling.read_text()) if isinstance(d, dict)]
        except yaml.YAMLError:
            continue
    values, error, _ = resolve(doc["spec"], objects, cluster="aws-0")
    check(
        f"{path.name} resolves against its sibling ConfigMap",
        error is None and len(values) > 1,
        f"{error!r}",
    )

# --- runlore's envFrom, BOTH states (TW7) --------------------------------------
# Flux merges spec.values LAST over the valuesFrom result, and later valuesFrom
# entries replace earlier ones -- for a LIST like envFrom, replace, never merge.
# That order is the whole wiring of the factory intake: envFrom cannot sit in
# spec.values (it would clobber the umbrella's four-entry list), and no static
# gate can see the resumed-umbrella render. So pin both states against the real
# manifests: suspended umbrella -> the base three entries, byte-equal to what
# spec.values carried before; resumed umbrella -> the factory principal (optional)
# fourth, the intake retired (feature 14 stage 2).

runlore_path = rb.REPO_ROOT / "observability" / "base" / "runlore" / "helmrelease.yaml"
runlore_doc = next(d for p, d in real if p == runlore_path)
runlore_objects = []
for sibling in sorted(runlore_path.parent.glob("*.yaml")):
    runlore_objects += [d for d in yaml.safe_load_all(sibling.read_text()) if isinstance(d, dict)]
factory_cm = next(
    d for d in yaml.safe_load_all(
        (rb.REPO_ROOT / "observability" / "base" / "runlore-factory" / "helm-values-configmap.yaml").read_text()
    ) if isinstance(d, dict)
)

check("runlore spec.values owns no envFrom (spec.values merges LAST)",
      "envFrom" not in (runlore_doc["spec"].get("values") or {}))
check("runlore wires the base CM first, the umbrella CM second and optional",
      [r["name"] for r in runlore_doc["spec"]["valuesFrom"]] == ["runlore-base-values", "runlore-factory-values"]
      and not runlore_doc["spec"]["valuesFrom"][0].get("optional")
      and runlore_doc["spec"]["valuesFrom"][1].get("optional") is True,
      f"{runlore_doc['spec']['valuesFrom']!r}")

BASE_ENV = [{"secretRef": {"name": n}}
            for n in ("runlore-credentials", "runlore-slack", "runlore-webhook")]

values, error, _ = resolve(runlore_doc["spec"], runlore_objects, cluster="aws-0")
check("umbrella suspended: envFrom renders the base three, as before",
      error is None and values.get("envFrom") == BASE_ENV,
      f"{error or values.get('envFrom')!r}")

values, error, _ = resolve(runlore_doc["spec"], runlore_objects + [factory_cm], cluster="aws-0")
# Feature 14 stage 2 (ai-native-ref v2.8.3) retires /intake/runlore: the intake Secret goes, and the factory
# principal's credentials stay, optional so that a cluster without the key keeps the client off.
check("umbrella resumed: envFrom renders four, the optional factory principal last",
      error is None and values.get("envFrom") == BASE_ENV + [
          {"secretRef": {"name": "runlore-factory-principal", "optional": True}}],
      f"{error or values.get('envFrom')!r}")

# --- A digest-pinned chartRef renders that digest, never a tag ---------------
# Flux resolves ref.digest before semver and tag. Rendering by tag (or with no
# --version, i.e. helm's latest) would validate a chart the cluster never pulls.
oci = {("OCIRepository", "c", "ns"): {"_kind": "OCIRepository", "url": "oci://r/c",
                                      "ref": {"digest": "sha256:ab", "tag": "1.0.0"}}}
source, chart, version = rb._resolve_chart({"chartRef": {"kind": "OCIRepository", "name": "c"}}, oci, "ns")
check("digest-pinned chartRef passes no --version", chart is None and version is None, f"{version!r}")
check("digest-pinned chartRef renders <url>@<digest>", rb.chartref_path(source) == "oci://r/c@sha256:ab",
      rb.chartref_path(source))
check("tag-pinned chartRef renders the bare url",
      rb.chartref_path({"url": "oci://r/c", "ref": {"tag": "1"}}) == "oci://r/c")

# --- An exactly pinned OCI chart is pulled once, then rendered from the cache (#2356) ---
import subprocess  # noqa: E402
import tempfile  # noqa: E402


def fake_helm(outcomes):
    """A `run` that answers each `helm pull` with the next outcome: a .tgz, or stderr and rc 1."""
    calls = []

    def run(cmd, **_):
        calls.append(cmd)
        stderr = outcomes.pop(0)
        if stderr is None:
            dest = cmd[cmd.index("--destination") + 1]
            (pathlib.Path(dest) / "c-1.0.0.tgz").write_text("chart")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 1, "", stderr)
    return run, calls


THROTTLED = 'Error: GET ".../manifests/1.0.0": response status code 429: toomanyrequests: Data limit exceeded'
with tempfile.TemporaryDirectory() as cache:
    run, calls = fake_helm([None])
    tgz, error = rb.cached_oci_chart("oci://r/c", "1.0.0", cache, run, lambda _: None)
    check("exact version: pulled once into the cache", error is None and tgz and pathlib.Path(tgz).exists()
          and calls[0][:5] == [rb.HELM_BIN, "pull", "oci://r/c", "--version", "1.0.0"], f"{tgz!r} {error!r} {calls!r}")
    again, _ = rb.cached_oci_chart("oci://r/c", "1.0.0", cache, run, lambda _: None)
    check("cache hit: no registry call", again == tgz and len(calls) == 1, f"{calls!r}")

    run, calls = fake_helm([THROTTLED, None])
    slept = []
    tgz, error = rb.cached_oci_chart("oci://r/c@sha256:ab", None, cache, run, slept.append)
    check("429: retried after a pause, then cached", error is None and tgz and len(calls) == 2 and slept == [20],
          f"{error!r} {calls!r} {slept!r}")
    check("digest pin passes no --version", "--version" not in calls[0], f"{calls[0]!r}")

    run, calls = fake_helm([THROTTLED] * 3)
    tgz, error = rb.cached_oci_chart("oci://r/d", "2.0.0", cache, run, lambda _: None)
    check("429 three times: fails loudly", tgz is None and "429" in (error or "") and len(calls) == 3, f"{error!r}")

    run, calls = fake_helm(["Error: chart not found"])
    tgz, error = rb.cached_oci_chart("oci://r/e", "3.0.0", cache, run, lambda _: None)
    check("other errors: no retry", tgz is None and len(calls) == 1 and "not found" in error, f"{error!r}")

    run, calls = fake_helm([])
    for version in (">=0.43.0 <1.0.0", None, "1.x"):
        tgz, error = rb.cached_oci_chart("oci://r/f", version, cache, run, lambda _: None)
        check(f"range or absent pin {version!r}: left to helm", (tgz, error) == (None, None) and not calls)

JWT_EXPIRED = "Error: failed to fetch https://github.com/oauth2-proxy/manifests/releases/download/oauth2-proxy-10.7.1/oauth2-proxy-10.7.1.tgz : 618 jwt:expired"
with tempfile.TemporaryDirectory() as cache:
    run, calls = fake_helm([None])
    tgz, error = rb.cached_http_chart("https://oauth2-proxy.github.io/manifests", "oauth2-proxy", "10.7.1", cache, run, lambda _: None)
    check("http exact version: pulled once into the cache", error is None and tgz and pathlib.Path(tgz).exists()
          and calls[0][:7] == [rb.HELM_BIN, "pull", "oauth2-proxy", "--repo", "https://oauth2-proxy.github.io/manifests", "--version", "10.7.1"],
          f"{tgz!r} {error!r} {calls!r}")
    again, _ = rb.cached_http_chart("https://oauth2-proxy.github.io/manifests", "oauth2-proxy", "10.7.1", cache, run, lambda _: None)
    check("http cache hit: no download", again == tgz and len(calls) == 1, f"{calls!r}")

    run, calls = fake_helm([JWT_EXPIRED, None])
    slept = []
    tgz, error = rb.cached_http_chart("https://oauth2-proxy.github.io/manifests", "oauth2-proxy", "10.7.4", cache, run, slept.append)
    check("http 618 jwt:expired: retried after a pause, then cached", error is None and tgz and len(calls) == 2 and slept == [2],
          f"{error!r} {calls!r} {slept!r}")

    run, calls = fake_helm([JWT_EXPIRED] * (len(rb.HTTP_RETRY_DELAYS) + 1))
    tgz, error = rb.cached_http_chart("https://oauth2-proxy.github.io/manifests", "oauth2-proxy", "10.7.5", cache, run, lambda _: None)
    check("http 618 exhausted: fails loudly", tgz is None and "618" in (error or "") and len(calls) == len(rb.HTTP_RETRY_DELAYS) + 1,
          f"{error!r} {len(calls)}")

    run, calls = fake_helm(["Error: chart not found"])
    tgz, error = rb.cached_http_chart("https://oauth2-proxy.github.io/manifests", "oauth2-proxy", "10.7.6", cache, run, lambda _: None)
    check("http other errors: no retry", tgz is None and len(calls) == 1 and "not found" in error, f"{error!r}")

    run, calls = fake_helm([])
    for version in (">=10.0.0", None, "10.x"):
        tgz, error = rb.cached_http_chart("https://oauth2-proxy.github.io/manifests", "oauth2-proxy", version, cache, run, lambda _: None)
        check(f"http range or absent pin {version!r}: left to helm", (tgz, error) == (None, None) and not calls)

print("== what is not a manifest ==")
for path, manifest in {
    "observability/tests/cert-manager.test.yaml": False,
    "apps/stacks.yaml": False,
    "observability/tests/vmrule.yaml": True,
    "observability/tests/nested/x.test.yaml": True,
    "observability/base/x.test.yaml": True,
    "apps/observability/tests/x.test.yaml": True,
}.items():
    check(f"{path}: {'rendered' if manifest else 'left out'}", rb.is_manifest(pathlib.Path(path)) is manifest)

print()
if FAILURES:
    print(f"FAIL: {len(FAILURES)} case(s): {', '.join(FAILURES)}", file=sys.stderr)
    sys.exit(1)
print("==> all cases passed")
