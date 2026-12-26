#!/usr/bin/env python3
# requires: python3 kustomize flux
"""RunLore's ledger backup containers, on both overlays: built by Flux's own substitution (`flux build
--dry-run`), then the HelmRelease's postRenderers applied to a StatefulSet shaped like the chart's.
Checks that the script survives postBuild, the container order, the user, the mounts and each cloud's env."""
import json
import pathlib
import subprocess
import sys
import tempfile

try:
    import yaml
except ImportError:
    print("PyYAML is not installed")
    sys.exit(77)

ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = (ROOT / "observability/base/runlore/scripts/ledger-backup.sh").read_text()
VARS = {"region": "r1", "cluster_name": "c1", "project_id": "p1", "storage_class": "sc", "domain_name": "d.test"}
CLOUDS = {
    "aws": ("observability/base/runlore", "r1-ogenki-runlore-ledger"),
    "gcp": ("observability/gcp-0/runlore", "p1-ogenki-runlore-ledger"),
}
# The parts of the chart's StatefulSet the patch leans on.
CHART = {
    "apiVersion": "apps/v1", "kind": "StatefulSet", "metadata": {"name": "runlore"},
    "spec": {"selector": {"matchLabels": {"a": "b"}}, "template": {"metadata": {"labels": {"a": "b"}}, "spec": {
        "containers": [{"name": "runlore", "image": "x", "volumeMounts": [
            {"name": "catalog", "mountPath": "/var/lib/runlore/catalog"}, {"name": "tmp", "mountPath": "/tmp"}]}],
        "volumes": [{"name": "config", "emptyDir": {}}, {"name": "tmp", "emptyDir": {}}]}},
        "volumeClaimTemplates": [{"metadata": {"name": "catalog"}}]},
}
problems = []


def check(ok, what):
    if not ok:
        problems.append(what)


def run(*cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    if p.returncode:
        sys.exit(f"{' '.join(cmd)}\n{p.stderr}")
    return p.stdout


def flux_build(path, tmp):
    ks = tmp / "ks.yaml"
    ks.write_text(json.dumps({"apiVersion": "kustomize.toolkit.fluxcd.io/v1", "kind": "Kustomization",
                              "metadata": {"name": "t", "namespace": "flux-system"},
                              "spec": {"path": f"./{path}", "sourceRef": {"kind": "GitRepository", "name": "x"},
                                       "postBuild": {"substitute": VARS}}}))
    out = run("flux", "build", "kustomization", "t", "--path", str(ROOT / path), "--kustomization-file", str(ks), "--dry-run")
    return [d for d in yaml.safe_load_all(out) if d]


def pod(patches, tmp):
    (tmp / "sts.yaml").write_text(yaml.safe_dump(CHART))
    (tmp / "kustomization.yaml").write_text(yaml.safe_dump({"resources": ["sts.yaml"], "patches": patches}))
    return yaml.safe_load(run("kustomize", "build", str(tmp)))["spec"]["template"]["spec"]


for cloud, (path, bucket) in CLOUDS.items():
    with tempfile.TemporaryDirectory() as d:
        tmp = pathlib.Path(d)
        docs = flux_build(path, tmp)
        by_kind = {(x["kind"], x["metadata"]["name"]): x for x in docs}
        cm = by_kind.get(("ConfigMap", "runlore-ledger-backup"))
        check(cm and cm["data"]["ledger-backup.sh"] == SCRIPT,
              f"{cloud}: the script in the ConfigMap differs from the file: Flux substituted its variables")
        hr = by_kind[("HelmRelease", "runlore")]
        spec = pod(hr["spec"]["postRenderers"][0]["kustomize"]["patches"], tmp)
        inits = spec.get("initContainers", [])
        check([c["name"] for c in inits] == ["ledger-restore", "ledger-save"], f"{cloud}: init containers, in order: {[c['name'] for c in inits]}")
        if len(inits) != 2:
            continue
        restore, save = inits
        check("restartPolicy" not in restore, f"{cloud}: ledger-restore must run to completion")
        check(save.get("restartPolicy") == "Always", f"{cloud}: ledger-save must be a native sidecar")
        check(restore["command"][:2] == ["sh", "-c"]
              and restore["command"][2].startswith("timeout -k 5 60 sh /scripts/ledger-backup.sh restore || echo 'ledger-backup: ERROR"),
              f"{cloud}: the restore must be bounded, log when killed and always exit 0")
        check(save["command"] == ["sh", "/scripts/ledger-backup.sh", "save"], f"{cloud}: save command")
        volumes = {v["name"]: v for v in spec["volumes"]} | {"catalog": {}}
        check(volumes.get("ledger-script", {}).get("configMap", {}).get("name") == "runlore-ledger-backup",
              f"{cloud}: ledger-script does not mount the script's ConfigMap")
        for c in inits:
            sc = c.get("securityContext", {})
            check(sc.get("runAsUser") == 65532 and sc.get("runAsNonRoot") and sc.get("readOnlyRootFilesystem")
                  and sc.get("allowPrivilegeEscalation") is False and sc.get("capabilities") == {"drop": ["ALL"]},
                  f"{cloud}/{c['name']}: security context")
            check(set(c.get("resources", {})) == {"requests", "limits"}, f"{cloud}/{c['name']}: requests and limits")
            mounts = {m["name"]: m["mountPath"] for m in c["volumeMounts"]}
            check(mounts == {"catalog": "/var/lib/runlore/catalog", "ledger-state": "/state",
                             "ledger-script": "/scripts", "ledger-tmp": "/tmp"}, f"{cloud}/{c['name']}: mounts {mounts}")
            check(set(mounts) <= set(volumes), f"{cloud}/{c['name']}: mounts a volume the pod does not have")
            env = {e["name"]: e.get("value") for e in c["env"]}
            check((env.get("CLOUD"), env.get("BUCKET_NAME"), env.get("CLUSTER_NAME"), env.get("HOME")) == (cloud, bucket, "c1", "/tmp"),
                  f"{cloud}/{c['name']}: env {env}")


def docs(rel):
    return [d for d in yaml.safe_load_all((ROOT / rel).read_text()) if d]


# The buckets outlive the cluster, and RunLore is never given a delete.
for rel in ("observability/aws-0/runlore-ledger/s3-bucket.yaml", "observability/gcp-0/runlore/gcs-bucket.yaml"):
    for d in docs(rel):
        check("Delete" not in d["spec"].get("managementPolicies", ["*"]) and "*" not in d["spec"].get("managementPolicies", ["*"]),
              f"{rel}: {d['kind']} may be deleted by Crossplane")
check("runlore-ledger" in yaml.safe_load((ROOT / "observability/aws-0/kustomization.yaml").read_text())["resources"],
      "aws-0 does not apply the ledger bucket")
policy = docs("security/base/epis/runlore.yaml")[0]["spec"]["policyDocument"]
actions = [a for s in json.loads(policy)["Statement"] for a in s["Action"] if a.startswith("s3:")]
check(sorted(actions) == ["s3:GetObject", "s3:ListBucket", "s3:PutObject"], f"aws: RunLore's S3 actions are {actions}")
grants = docs("observability/gcp-0/runlore/workloadidentity.yaml")[0]["spec"].get("bucketRoles", [])
check(sorted(g["role"] for g in grants) == ["roles/storage.objectCreator", "roles/storage.objectViewer"],
      f"gcp: RunLore's bucket roles are {grants}")
# Pod Identity variables are injected only when a pod is created, so observability must wait for the
# association: it depends on eks-pod-identities, which waits for what it health-checks.
checks = docs("clusters/aws-0/security/eks-pod-identities.yaml")[0]["spec"]["healthChecks"]
check(any((c["kind"], c["name"], c["namespace"]) == ("EPI", "xplane-runlore", "runlore") for c in checks),
      "aws-0 does not wait for RunLore's Pod Identity")

if problems:
    print("\n".join(problems))
    sys.exit(1)
print("PASS: both overlays add the ledger backup containers, and the script survives Flux substitution")
