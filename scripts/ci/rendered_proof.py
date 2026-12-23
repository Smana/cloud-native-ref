#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare two directories of rendered manifests and write proof.json, version 1.

Usage: rendered_proof.py BASE_DIR HEAD_DIR --base SHA --head SHA [--changed FILE] [--out proof.json]

It reads every file under each directory and knows nothing about how they were rendered. A
directory also holds rendered.txt: one <namespace>/<name> per HelmRelease name whose every release
was rendered into it, with - for a manifest that names no namespace.

What it cannot fully compare is listed, so that Maku's gate refuses it:
  - a file that is not .yaml or .yml, a document without a kind and a symbolic link (by its target)
    are compared whole, and listed as file/File/-/<path, with %2F for />;
  - unseen holds every GitRepository whose ref changes, an OCIRepository whose tag moves without being
    rendered on both sides, a HelmRelease whose spec changes without being rendered on both sides, and
    every file of --changed (NUL-separated paths) that neither directory holds.

These values change at every render, so they are blanked on both sides and never reported:
  - the caBundle of a webhook configuration, an APIService or a CRD's conversion webhook;
  - a metadata.annotations entry starting with checksum/ (what it sums is compared itself);
  - a render timestamp, 2026-12-23-10-20-30, in metadata.name.
An object that another file holds on the other side is removed and added: the file says which release,
cluster or kind of render it belongs to.
Any other random value is a change, and Maku's gate then asks a maintainer. So render a chart whose
inputs did not move once, and give both sides that output: render.py does.

A change is a path, never its value, but for the few fields Maku can allow. Of a Secret, those are
its version labels only, and of a SecretList none.
Exit 0: proof.json is written. Exit 1: nothing is proven, because a side holds no object, or a .yaml or
.yml file of it is not YAML, has a key twice in one mapping, or holds an object without readable
metadata or one that reads as a file.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import sys

import yaml

MAX_BYTES, MAX_CHANGES, MAX_UNSEEN, MAX_TEXT = 1 << 20, 2000, 200, 1024  # Maku's own bounds
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}")
VERSION_LABELS = {"app.kubernetes.io/version", "helm.sh/chart", "chart", "version"}
TEMPLATE_VERSION_LABELS = {"app.kubernetes.io/version", "helm.sh/chart"}  # a Service may select the other two
VERSION_LABEL = re.compile(
    r"(|spec\.template\.|spec\.jobTemplate\.|spec\.jobTemplate\.spec\.template\.)metadata\.labels\[([^\]]+)\]")
PLAIN_KEY = re.compile(r"[A-Za-z0-9_-]+")
KEYED = {"labels", "annotations", "matchLabels", "nodeSelector", "data", "stringData", "binaryData"}


class Unproven(Exception):
    """A side that cannot be compared: the job fails."""


class DuplicateKey(yaml.constructor.ConstructorError):
    """A mapping with one key twice: two readers may disagree on which counts."""


class Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    """The safe loader, which alone refuses a plain "=": Prometheus' CRDs hold one. It also takes
    one key twice, which this one does not."""

    def flatten_mapping(self, node):
        # Before "<<" is merged in: a key may override a merged one, and merging rewrites node.
        if not getattr(node, "checked", False):
            node.checked = True
            written, built = set(), set()
            for key, _ in node.value:
                if isinstance(key, yaml.ScalarNode) and key.tag != "tag:yaml.org,2002:merge":
                    value = "=" if key.tag == "tag:yaml.org,2002:value" else self.construct_object(key)
                    if key.value in written or value in built:  # 1 and "1" are one key in JSON
                        raise DuplicateKey(None, None, "a key is there twice", key.start_mark)
                    written.add(key.value)
                    built.add(value)
        super().flatten_mapping(node)


Loader.add_constructor("tag:yaml.org,2002:value", lambda _, node: node.value)


# Where an API server or a controller fills in a certificate, by (group, kind).
CA_BUNDLES = {
    ("admissionregistration.k8s.io", "ValidatingWebhookConfiguration"): ["webhooks.*.clientConfig.caBundle"],
    ("admissionregistration.k8s.io", "MutatingWebhookConfiguration"): ["webhooks.*.clientConfig.caBundle"],
    ("apiregistration.k8s.io", "APIService"): ["spec.caBundle"],
    ("apiextensions.k8s.io", "CustomResourceDefinition"): [
        "spec.conversion.webhook.clientConfig.caBundle", "spec.conversion.webhookClientConfig.caBundle"],
}
ANNOTATIONS = ["metadata.annotations", "spec.template.metadata.annotations",
               "spec.jobTemplate.metadata.annotations", "spec.jobTemplate.spec.template.metadata.annotations"]
ABSENT = object()  # a key that is not there, which is not a null


def blank(node, steps, change):
    """A copy of node with change applied at steps; "*" is every entry of a list. The rest is shared,
    so that an alias of the same value elsewhere keeps it."""
    if not steps:
        return change(node)
    step, rest = steps[0], steps[1:]
    if step == "*" and isinstance(node, list):
        return [blank(item, rest, change) for item in node]
    if isinstance(node, dict) and step in node:
        return {**node, step: blank(node[step], rest, change)}
    return node


def scrub(doc):
    """doc without what changes at every render."""
    group = str(doc.get("apiVersion", "")).split("/")[0]
    for path in CA_BUNDLES.get((group, doc["kind"]), []):
        doc = blank(doc, path.split("."), lambda v: "" if isinstance(v, str) else v)
    for path in ANNOTATIONS:
        doc = blank(doc, path.split("."), lambda v: {
            k: "" if str(k).startswith("checksum/") and isinstance(x, str) else x
            for k, x in v.items()} if isinstance(v, dict) else v)
    return blank(doc, ["metadata", "name"], lambda v: TIMESTAMP.sub("<time>", v) if isinstance(v, str) else v)


def escape(name):
    """name as one segment of an identity: Maku reads the kind by counting "/" from the end."""
    for char, code in (("%", "%25"), ("/", "%2F"), ("\\", "%5C")):
        name = name.replace(char, code)
    return name.encode("utf-8", "backslashreplace").decode()


def file_id(path):
    return "file/File/-/" + escape(path)


def identity(doc, path):
    """doc's <apiVersion>/<Kind>/<namespace or ->/<name>, where an object without a name takes path, its
    file's; Unproven when its metadata is malformed."""
    meta = doc.get("metadata")
    meta = {} if meta is None else meta
    version, kind = doc.get("apiVersion", "?"), doc["kind"]
    if not isinstance(meta, dict):
        raise Unproven("metadata is not a mapping")
    namespace, name = meta.get("namespace") or "-", meta.get("name") or path
    if not all(isinstance(v, str) for v in (version, kind, namespace, name)):
        raise Unproven("apiVersion, kind, namespace or name is not text")
    return "/".join([version, escape(kind), escape(namespace), escape(name)])


def flatten(doc, position):
    """(position, document) for doc, or for each item of a core List, however deep."""
    if (isinstance(doc, dict) and doc.get("kind") == "List" and doc.get("apiVersion", "v1") == "v1"
            and isinstance(doc.get("items"), list)):
        for index, item in enumerate(doc["items"], 1):
            yield from flatten(item, f"{position}.{index}")
    elif doc is not None:
        yield position, doc


def documents(path):
    """(position, document) for every document of a YAML file, Lists unwrapped."""
    for index, doc in enumerate(yaml.load_all(path.read_text(encoding="utf-8"), Loader=Loader), 1):
        yield from flatten(doc, str(index))


def is_object(doc):
    return isinstance(doc, dict) and bool(doc.get("kind")) and not (
        doc["kind"] == "List" and doc.get("apiVersion", "v1") == "v1")


def shown(line):
    """line for the log: a file's name or a key in it starts no other line and no GitHub workflow command."""
    line = "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in line)
    return line.replace("::", ":\\u003a").replace("##[", "##\\u005b")


def text(value):
    """value spelled out with its types, so that a date, a string and a number never look alike."""
    if value is ABSENT:
        return "absent"
    if isinstance(value, dict):
        return "{%s}" % ",".join(sorted(f"{text(k)}:{text(v)}" for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return "[%s]" % ",".join(map(text, value))
    if isinstance(value, set):
        return "set[%s]" % ",".join(sorted(map(text, value)))
    return f"{type(value).__name__} {value!r}"


def files(base):
    for root, dirs, names in os.walk(base):
        links = [d for d in dirs if os.path.islink(os.path.join(root, d))]
        for name in names + links:
            yield pathlib.Path(root) / name


def load(directory):
    """The objects of a directory by identity, each a list in load order: two layers may render one
    object. What is not an object is there too, per file, under file_id and as one string. Then, by
    identity again, the file of each object in the list."""
    base = pathlib.Path(directory)
    objects, places, found = {}, {}, False
    for path in sorted(files(base)):
        relative = path.relative_to(base).as_posix()
        if relative == "rendered.txt":
            continue
        try:
            if path.is_symlink():
                objects[file_id(relative)] = ["link " + os.readlink(path)]
                continue
            if path.suffix not in (".yaml", ".yml"):
                objects[file_id(relative)] = ["bytes " + hashlib.sha256(path.read_bytes()).hexdigest()]
                continue
            whole = []
            for _, doc in documents(path):
                if is_object(doc):
                    doc = scrub(doc)
                    text(doc)  # a recursive alias fails here
                    key = identity(doc, relative)
                    if key.startswith(file_id("")):
                        raise Unproven("an object reads as a file")
                    objects.setdefault(key, []).append(doc)
                    places.setdefault(key, []).append(relative)
                    found = True
                else:
                    whole.append(text(doc))
            if whole:
                objects[file_id(relative)] = ["\n".join(whole)]
        except Exception as err:  # PyYAML's constructors raise ValueError and KeyError too
            # Never the text, chained or not: it may be a Secret's.
            raise Unproven(f"{path}: {type(err).__name__}") from None
    if not found:
        raise Unproven(f"{directory}: no manifest was rendered")
    return objects, places


def rendered(directory):
    path = pathlib.Path(directory) / "rendered.txt"
    return set(path.read_text(encoding="utf-8").split()) if path.is_file() else set()


def differences(old, new, path=""):
    """Every path where old and new differ, with both values: (path, old, new)."""
    if text(old) == text(new):
        return
    if isinstance(old, dict) and isinstance(new, dict) and all(isinstance(k, str) for k in [*old, *new]):
        parent = path.rsplit(".", 1)[-1]
        for key in sorted(set(old) | set(new)):
            name = key
            if parent in KEYED or not PLAIN_KEY.fullmatch(name):
                name = f"[{name}]"
            else:
                name = f".{name}" if path else name
            yield from differences(old.get(key, ABSENT), new.get(key, ABSENT), path + name)
        return
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        names = [[item.get("name") for item in side] if all(isinstance(i, dict) for i in side) else None for side in (old, new)]
        if names[0] == names[1]:  # the same named entries in the same order, or entries without names
            for a, b in zip(old, new):
                yield from differences(a, b, path + "[]")
            return
    yield (path + "[]" if isinstance(old, list) or isinstance(new, list) else path or "."), old, new


def allowable(doc, path):
    """The fields whose values Maku's gate reads (versions): no other value leaves this script."""
    kind, api = doc["kind"], doc.get("apiVersion", "")
    label = VERSION_LABEL.fullmatch(path)
    if kind == "SecretList":
        return False
    if kind == "Secret":
        return bool(label and label.group(1) == "" and label.group(2) in VERSION_LABELS)
    return (path.rsplit(".", 1)[-1] == "image"
            or bool(label and label.group(2) in (TEMPLATE_VERSION_LABELS if label.group(1) else VERSION_LABELS))
            or kind == "HelmRelease" and api.startswith("helm.toolkit.fluxcd.io/") and path == "spec.chart.spec.version"
            or kind == "OCIRepository" and api.startswith("source.toolkit.fluxcd.io/")
            and path in ("spec.ref.tag", "spec.ref.digest"))


def compare(base, head, places):
    """The changes between two loaded sides, in order. places holds the files of each side's objects."""
    for key in sorted(set(base) | set(head)):
        old, new = base.get(key, []), head.get(key, [])
        if len(old) != len(new):
            yield {"object": key, "op": "added" if len(new) > len(old) else "removed"}
            continue
        if places[0].get(key) != places[1].get(key):  # as many, but not in the same files
            yield {"object": key, "op": "removed"}
            yield {"object": key, "op": "added"}
            continue
        seen = set()
        for a, b in zip(old, new):
            if isinstance(a, str) or isinstance(b, str):  # a file, compared whole
                if text(a) != text(b):
                    yield {"object": key, "op": "changed", "field": "content"}
                continue
            for path, before, after in differences(a, b):
                change = {"object": key, "op": "changed", "field": path}
                if allowable(a, path) and isinstance(before, str) and isinstance(after, str):
                    change.update({"from": before, "to": after})
                if text(change) not in seen:
                    seen.add(text(change))
                    yield change


def mapping(value):
    return value if isinstance(value, dict) else {}


def unseen(changes, base, head, seen):
    """The sources that moved and whose content the render does not show."""
    used = set()
    for side in (base, head):
        sources = set()
        for key, docs in side.items():
            _, kind, namespace, name = key.rsplit("/", 3)
            ref = mapping(mapping(mapping(docs[0]).get("spec")).get("chartRef"))
            if kind == "HelmRelease" and f"{namespace}/{name}" in seen and ref:
                sources.add((str(ref.get("kind")), str(ref.get("namespace") or namespace), str(ref.get("name"))))
        used = sources if side is base else used & sources
    out = []
    for change in changes:
        _, kind, namespace, name = change["object"].rsplit("/", 3)
        path = change.get("field", "")
        moved = (kind == "GitRepository" and path.startswith("spec.ref")
                 or kind == "OCIRepository" and path.startswith("spec.ref") and (kind, namespace, name) not in used
                 or kind == "HelmRelease" and (path == "spec" or path.startswith("spec."))
                 and f"{namespace}/{name}" not in seen)
        if moved and change["object"] not in out:
            out.append(change["object"])
    return out


def covered(directory, path):
    """Whether directory holds the repository's file at path, so that it was compared."""
    file = pathlib.Path(directory) / path
    return path != "rendered.txt" and (file.is_file() and not file.is_symlink()
                                       or pathlib.Path(f"{file}.symlink").is_file())


def dump(report):
    """The text that is written, which MAX_BYTES bounds."""
    return json.dumps(report, indent=1) + "\n"


def proof(base_dir, head_dir, base_sha, head_sha, changed=()):
    """The report. changed are the paths the pull request changes, to find those neither side holds."""
    try:
        (base, base_places), (head, head_places) = load(base_dir), load(head_dir)
        changes = list(compare(base, head, (base_places, head_places)))
        hidden = unseen(changes, base, head, rendered(base_dir) & rendered(head_dir))
        hidden += [file_id(p) for p in changed if not (covered(base_dir, p) or covered(head_dir, p))]
        if len(hidden) > MAX_UNSEEN:  # past it Maku reads no report, and nobody sees why
            hidden[MAX_UNSEEN - 1:] = [f"and {len(hidden) - MAX_UNSEEN + 1} more"]
        report = {"version": 1, "head": head_sha, "base": base_sha, "truncated": False, "changes": changes,
                  "unseen": hidden}
        long = any(len(str(v).encode("utf-8", "surrogatepass")) > MAX_TEXT
                   for v in [*hidden, *(v for c in changes for v in c.values())])
        if long or len(changes) > MAX_CHANGES or len(dump(report).encode()) > MAX_BYTES:
            report.update({"truncated": True, "changes": [], "unseen": []})
        return report
    except Unproven:
        raise
    except Exception as err:  # as in load: the type, never the text
        raise Unproven(type(err).__name__) from None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare two renders and write proof.json.")
    parser.add_argument("base_dir")
    parser.add_argument("head_dir")
    parser.add_argument("--base", required=True, help="the commit the base was rendered from")
    parser.add_argument("--head", required=True, help="the pull request's head commit")
    parser.add_argument("--changed", help="a file of NUL-separated paths the pull request changes")
    parser.add_argument("--out", default="proof.json")
    args = parser.parse_args(argv)
    try:
        paths = pathlib.Path(args.changed).read_bytes().split(b"\0") if args.changed else []
        report = proof(args.base_dir, args.head_dir, args.base, args.head, [os.fsdecode(p) for p in paths if p])
    except Unproven as err:
        print(shown(f"nothing is proven: {err}"), file=sys.stderr)
        return 1
    pathlib.Path(args.out).write_text(dump(report), encoding="utf-8")
    print(f"{len(report['changes'])} changes, {len(report['unseen'])} unseen sources, truncated: {report['truncated']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
