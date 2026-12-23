"""What render-bundle.py may claim to have rendered, for the rendered proof.

Maku may merge an update alone when rendered_proof.py reports that only versions changed, so a
release is listed in rendered.txt only when its render is known to be what Flux deploys. Every rule
here that does not recognise something leaves the release out: its next change is then `unseen`, and
a maintainer decides. A release left out is still rendered and compared.
"""
import collections
import os
import pathlib
import re
import shutil
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
import rendered_proof  # noqa: E402 - scripts/ci/rendered_proof.py, a copy of Maku's

# What both clusters run (opentofu/{aws/eks,gcp/gke}/init/variables.tf, held by test-proof.py).
# KUBE_VERSION in render-bundle.py is older, and a chart that asks would hide what it adds since.
KUBE_VERSION = "1.37.0"
# What the clusters serve and charts ask for by .Capabilities.APIVersions, beyond helm's built-ins.
API_VERSIONS = ("monitoring.coreos.com/v1", "monitoring.coreos.com/v1/ServiceMonitor",
                "monitoring.coreos.com/v1/PodMonitor", "monitoring.coreos.com/v1/PrometheusRule",
                "networking.k8s.io/v1/Ingress", "policy/v1/PodDisruptionBudget")

# gcp-0's own variables that render-bundle.py has no fixture for, as opentofu/gcp/workforce-identity
# sets them: without one, a release that uses it is left out.
FIXTURES = {"zitadel_project_id": "388252679236747629", "workforce_pool_id": "ogenki-zitadel"}

EXACT = re.compile(r"v?\d+\.\d+\.\d+([-+][0-9A-Za-z.+-]+)?")
# The keys of a HelmRelease that are applied here, or that change nothing it deploys.
RELEASE_KEYS = {"chart", "chartRef", "values", "valuesFrom", "postRenderers", "releaseName", "targetNamespace",
                "interval", "timeout", "install", "upgrade", "uninstall", "rollback", "test", "driftDetection",
                "dependsOn", "suspend", "maxHistory", "serviceAccountName"}
CHART_KEYS = {"chart", "version", "sourceRef", "interval", "reconcileStrategy", "verify"}
# Those of a Flux Kustomization, but for patches, which are read. targetNamespace is not here.
KUSTOMIZATION_KEYS = {"interval", "retryInterval", "timeout", "path", "sourceRef", "prune", "deletionPolicy", "wait",
                      "healthChecks", "healthCheckExprs", "dependsOn", "serviceAccountName", "kubeConfig", "suspend",
                      "force", "commonMetadata", "decryption", "postBuild"}
SOURCES = {"ocirepository", "gitrepository"}
# Patched after the render, these would change what a release deploys.
DEPLOYING = {"helmrelease", "helmrepository", "kustomization", "configmap", "secret"}


def mapping(value):
    return value if isinstance(value, dict) else {}


def items(value):
    return value if isinstance(value, list) else []


def unresolved(value):
    """Whether a Flux substitution is left in value; "$${" is Flux's escape."""
    return "${" in rendered_proof.text(value).replace("$${", "")


def read_values(raw):
    """The values of a ConfigMap's key; an exception when it is not one YAML mapping with each key once."""
    parsed = yaml.load(raw, Loader=rendered_proof.Loader)
    if parsed is not None and not isinstance(parsed, dict):
        raise ValueError("not a mapping")
    return parsed


def release_key(doc):
    meta = mapping(doc.get("metadata"))
    return f"{meta.get('namespace') or '-'}/{meta.get('name')}"


def source_key(ref, namespace):
    return ref.get("kind"), ref.get("name"), ref.get("namespace") or namespace


class Sources:
    """Every source object that is applied, by (kind, name, namespace), each with all its specs: two
    clusters may patch one differently, and which one a release gets is then not known."""

    def __init__(self, docs):
        self.specs = collections.defaultdict(list)
        for doc in docs:
            if doc.get("kind") in ("HelmRepository", "OCIRepository", "GitRepository"):
                meta, spec = mapping(doc.get("metadata")), dict(mapping(doc.get("spec")))
                spec.pop("suspend", None)
                known = self.specs[(doc["kind"], meta.get("name"), meta.get("namespace"))]
                if spec not in known:
                    known.append(spec)

    def why_not(self, ref, namespace, version):
        """Why the chart behind ref is not known exactly, or None."""
        kind = ref.get("kind")
        specs = self.specs.get(source_key(ref, namespace), [])
        if len(specs) != 1:
            return f"its {kind} is there {len(specs)} times, or in another namespace"
        if unresolved(specs[0]):
            return f"its {kind} holds a substitution"
        if kind == "HelmRepository":
            return None if EXACT.fullmatch(str(version or "")) else "spec.chart.spec.version is not one exact version"
        if kind != "OCIRepository":
            return f"a chart from a {kind}"
        pin = mapping(specs[0].get("ref"))
        if pin.get("digest"):
            return None
        tags = [pin[key] for key in ("tag", "semver") if key in pin]
        if len(tags) == 1 and EXACT.fullmatch(str(tags[0])):
            return None
        return "its OCIRepository pins no exact version"


def why_not_rendered(doc, sources, value_objects, overridden):
    """Why the render of the HelmRelease doc may not be what Flux deploys, or None. doc holds its
    Flux substitutions, value_objects the ConfigMaps of its overlay by (namespace, kind, name)."""
    spec = mapping(doc.get("spec"))
    namespace = mapping(doc.get("metadata")).get("namespace") or "default"
    if overridden:
        return "a value is replaced for the render (CHART_RENDER_OVERRIDES)"
    for key in spec:
        if key not in RELEASE_KEYS:
            return f"spec.{key}"
    if unresolved(spec):
        return "a substitution that no fixture resolves"
    if mapping(spec.get("upgrade")).get("preserveValues"):
        return "spec.upgrade.preserveValues"
    for index, ref in enumerate(items(spec.get("valuesFrom"))):
        where = f"spec.valuesFrom[{index}]"
        if set(ref) - {"kind", "name", "valuesKey", "optional"}:
            return f"{where}: a key other than kind, name, valuesKey and optional"
        if ref.get("kind") != "ConfigMap":
            return f"{where}: a {ref.get('kind')}, whose content is in no manifest"
        raw = mapping(mapping(value_objects.get((namespace, "ConfigMap", ref.get("name")))).get("data")).get(
            ref.get("valuesKey") or "values.yaml")
        if not isinstance(raw, str):
            return f"{where}: absent from its overlay"
        if unresolved(raw):
            return f"{where}: a substitution that no fixture resolves"
        try:
            read_values(raw)
        except Exception as err:  # the type only: the text may be a value
            return f"{where}: {type(err).__name__}"
    renderers = items(spec.get("postRenderers"))
    if len(renderers) > 1 or any(set(r) != {"kustomize"} or set(mapping(r["kustomize"])) - {"patches", "images"}
                                 for r in renderers):
        return "spec.postRenderers: more than one, or more than kustomize's patches and images"
    if spec.get("chartRef"):
        return sources.why_not(spec["chartRef"], namespace, None)
    for key in mapping(spec.get("chart")):
        if key not in ("spec", "metadata"):
            return f"spec.chart.{key}"
    chart = mapping(mapping(spec.get("chart")).get("spec"))
    for key in chart:
        if key not in CHART_KEYS:
            return f"spec.chart.spec.{key}"
    return sources.why_not(mapping(chart.get("sourceRef")), namespace, chart.get("version"))


def kustomization_effects(docs):
    """(why no release is listed or None, [(source kind, name pattern)] that a patch may change), from
    the Flux Kustomizations that apply a directory of this tree. Another repository's content is not
    rendered at all: its GitRepository or OCIRepository is unseen when its ref moves."""
    patched = []
    for doc in docs:
        if doc.get("kind") != "Kustomization" or not str(doc.get("apiVersion")).startswith("kustomize.toolkit.fluxcd.io/"):
            continue
        spec = mapping(doc.get("spec"))
        if not pathlib.Path(str(spec.get("path") or ".").lstrip("/")).is_dir():
            continue
        where = f"Kustomization/{release_key(doc)}: spec."
        for key in spec:
            if key != "patches" and key not in KUSTOMIZATION_KEYS:
                return where + key, []
        if mapping(spec.get("postBuild")).get("substitute"):
            return where + "postBuild.substitute", []
        for index, entry in enumerate(items(spec.get("patches"))):
            target = mapping(mapping(entry).get("target"))
            kind = target.get("kind")
            # kind is a regular expression in Kustomize, so only plain letters are understood.
            if (not isinstance(kind, str) or not re.fullmatch("[A-Za-z]+", kind) or kind.lower() in DEPLOYING
                    or set(entry) - {"patch", "target"}):
                return f"{where}patches[{index}]", []
            if kind.lower() in SOURCES:
                patched.append((kind, str(target.get("name") or ".*")))
    return None, patched


def list_rendered(outdir, tasks, docs):
    """Write rendered.txt: one <namespace>/<name> for each name whose every HelmRelease was rendered in
    full. tasks are (doc, why not or None); docs every object the bundle applies."""
    reason, patched = kustomization_effects(docs)
    if reason:
        print(f"not listed as rendered, every release: {reason}", file=sys.stderr)
    # A source that also feeds something that is not rendered must stay unseen when it moves.
    doubtful = {source_key(mapping(mapping(doc.get("spec")).get("sourceRef")), mapping(doc.get("metadata")).get("namespace"))
                for doc in docs if doc.get("kind") == "Kustomization"}
    rendered = {id(doc) for doc, why in tasks if why is None}
    releases = [doc for doc in docs if doc.get("kind") == "HelmRelease"]

    def chart_ref(doc):
        ref = mapping(mapping(doc.get("spec")).get("chartRef"))
        return source_key(ref, mapping(doc.get("metadata")).get("namespace")) if ref else None

    doubtful |= {chart_ref(doc) for doc in releases if id(doc) not in rendered} - {None}

    def moved_elsewhere(doc):
        spec = mapping(doc.get("spec"))
        ref = spec.get("chartRef") or mapping(mapping(spec.get("chart")).get("spec")).get("sourceRef")
        ref = mapping(ref)
        return chart_ref(doc) in doubtful or any(
            kind.lower() == str(ref.get("kind")).lower() and re.search(name, str(ref.get("name"))) for kind, name in patched)

    whole = collections.defaultdict(lambda: True)
    for doc in releases:
        why = None if id(doc) in rendered else "see above"
        if why is None and moved_elsewhere(doc):
            why = "its source is patched by Flux, or shared with something that is not rendered"
            print(f"not listed as rendered: {release_key(doc)}: {why}", file=sys.stderr)
        whole[release_key(doc)] &= why is None and reason is None
    # A source file may leave the namespace to its Kustomization: -/<name> stands for all of them.
    names = collections.defaultdict(lambda: True)
    for key, every in whole.items():
        names["-/" + key.split("/", 1)[1]] &= every
    listed = sorted(key for key, every in {**whole, **names}.items() if every)
    with open(outdir / "rendered.txt", "x", encoding="utf-8") as out:
        out.writelines(f"{key}\n" for key in listed)


def consumed_files(overlays):
    """The repository's files that `kustomize build` reads for overlays. A field this does not know
    leaves its file out, so that a change of it is unseen."""
    files, stack, done = set(), [pathlib.Path(o) for o in overlays], set()
    while stack:
        directory = stack.pop()
        kustomization = directory / "kustomization.yaml"
        if directory in done or not kustomization.is_file():
            continue
        done.add(directory)
        files.add(kustomization)
        named = []
        for doc in yaml.load_all(kustomization.read_text(encoding="utf-8"), Loader=rendered_proof.Loader):
            doc = mapping(doc)
            for key in ("resources", "components", "bases", "patchesStrategicMerge", "configurations", "crds",
                        "generators", "transformers", "validators"):
                named += items(doc.get(key))
            for key in ("patches", "patchesJson6902", "replacements"):
                named += [mapping(entry).get("path") for entry in items(doc.get(key))]
            for key in ("configMapGenerator", "secretGenerator"):
                for entry in map(mapping, items(doc.get(key))):
                    named += [str(f).split("=", 1)[-1] for f in items(entry.get("files"))]
                    named += items(entry.get("envs")) + [entry.get("env")]
        for name in named:
            if not isinstance(name, str) or "\n" in name:
                continue
            path = pathlib.Path(os.path.normpath(directory / name))
            if path.is_absolute() or path.parts[:1] == ("..",):
                continue
            if path.is_dir():
                stack.append(path)
            elif path.is_file():
                files.add(path)
    return files


def copy_sources(files, outdir):
    """Copy files to their repository paths under outdir: rendered_proof.py compares them as written
    too, and a changed file (--changed) that is not among them is unseen."""
    for path in files:
        target = outdir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
