---
title: Policies
weight: 30
description: Kyverno admission policies, CiliumNetworkPolicy default-deny, RBAC, and the pod security context baseline enforced on every workload.
lastVerified: 2026-12-18
---

Where [OpenBao]({{< relref "/docs/platform/security/openbao.md" >}}) and
[PKI & Secrets]({{< relref "/docs/platform/security/pki-and-secrets.md" >}})
cover credentials and certificates, this page covers what's enforced once a
workload is actually running. The rules themselves are the [Platform
Constitution]({{< relref "/docs/reference/platform-constitution.md#3-security-defaults" >}}) —
this page is how the platform implements them.

## Admission: Kyverno

Two `HelmRelease`s in `security/base/kyverno/`, both on the same chart version:

| Release | What it installs | Values worth knowing |
|---|---|---|
| `kyverno` | The controllers: admission, background, cleanup, reports | `crds.install: false`; two admission replicas with a PDB (`minAvailable: 1`) and the `platform-critical` PriorityClass; `uninstall.disableHooks: true` |
| `kyverno-policies` | The upstream pack implementing the Kubernetes Pod Security Standards as `ClusterPolicy` resources | `values: {}` — the enforced set and its failure action (audit vs. enforce) are the chart's defaults, not hand-picked here |

Policies written for this platform, rather than inherited from the pack, come
with the AI platform: its artifact adds Kyverno `ValidatingPolicy` resources in
`Deny` mode that keep agent runs from importing secrets or minting the token
audiences reserved for agents
([host contract](https://airef.ogenki.io/docs/reference/host-contract/)).

The CRDs come from `crds/base/kustomization-kyverno.yaml`, alongside every
other CRD this repository installs ahead of the controller that consumes it.
The controller's other settings each guard a failure mode:

- **The admission webhooks fail closed.** With no ready endpoint, the API
  server rejects every matching create cluster-wide. Two replicas spread
  across nodes and a PodDisruptionBudget mean one lost node or spot instance
  never empties the Service.
- **`platform-critical` keeps the webhook from being preempted first.**
  `security/base/kyverno/priorityclass.yaml` defines it at `1000000000`, the
  highest value a user-defined class may take. At priority 0 a DaemonSet pod
  landing during a rebuild can evict the admission controller, and any Helm
  install that hits the gap fails. It is not `system-cluster-critical` because
  GKE restricts the `system-*` classes outside `kube-system`.
- **`uninstall.disableHooks: true`** stops Helm's remediation from looping. The
  chart's pre-delete hook scales the admission controller to zero through the
  `kyverno-admission-controller` ServiceAccount, which does not exist after a
  failed install — without the flag, every uninstall-and-retry waits out the
  hook's five-minute timeout and fails again.

## Network: CiliumNetworkPolicy default-deny

The constitution requires a `CiliumNetworkPolicy` on every pod-running
workload, default-deny with explicit allow. In Cilium, default-deny is
**per-direction** — a policy only puts an endpoint into default-deny for a
direction if it has a rules section for that direction, so an egress-only
policy silently leaves ingress wide open unless you ask for both explicitly:

```yaml
spec:
  enableDefaultDeny:
    ingress: true
    egress: true
```

The OpenBao snapshot CronJob's policy
(`security/base/openbao-snapshot/network-policy.yaml`) is a working example
of the traps that show up once you write these for real:

- **DNS egress** needs an explicit rule to `kube-dns` on port 53 before
  anything else can resolve — including the AWS SDK resolving STS and S3
  endpoints.
- **The credential endpoint needs a different rule on each cloud.** EKS Pod
  Identity's agent (`169.254.170.23`) runs on the node's host network, so
  Cilium classifies it as the `host` entity and a `toCIDR` rule silently
  fails: use `toEntities: [host]` on port 80. GKE's metadata server
  (`169.254.169.254`) is the opposite: iptables redirects it only after
  Cilium has classified it as `world`, so `host` never matches. Use
  `toCIDR: 169.254.169.254/32` on port 80; gcp-0 patches this policy to do so.
- **`toEntities: world` on 443 is a deliberate, bounded exception**, not a
  general escape hatch. It's acceptable here only because the workload is a
  one-shot CronJob with a TTL, S3's endpoint topology fans out past what a
  single-segment FQDN match can follow, restricted PSS is already enforced,
  and IAM is scoped. Every other port stays denied. A long-lived serving
  workload doesn't get this exception — it gets a tighter `toFQDNs` rule or
  two separate policies.
- **A Tailscale egress proxy may be the first hop.** When the `openbao`
  Service takes its remote form (`security/base/openbao-endpoint/remote`), the
  name resolves to the Tailscale operator's egress `ProxyGroup`, so the policy
  allows the `ts-proxies` pods — with no port, because the operator maps 8200
  onto a container port it picks itself, and Cilium matches egress after
  service translation.

```yaml
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata:
  name: openbao-snapshot
spec:
  endpointSelector:
    matchLabels:
      k8s:app.kubernetes.io/instance: openbao
  enableDefaultDeny:
    ingress: true
    egress: true
  egress:
    - toEndpoints:
        - matchLabels:
            k8s:io.kubernetes.pod.namespace: kube-system
            k8s:k8s-app: kube-dns
      toPorts:
        - ports: [{ port: "53", protocol: UDP }, { port: "53", protocol: TCP }]
    - toEntities: [host]
      toPorts:
        - ports: [{ port: "80", protocol: TCP }]   # EKS Pod Identity agent
    - toCIDR: ["${openbao_cidr}"]                  # VPC CIDR on AWS, node subnet on GCP
      toPorts:
        - ports: [{ port: "8200", protocol: TCP }]  # OpenBao, via the internal LB
    - toEndpoints:                                  # OpenBao, via a Tailscale egress proxy
        - matchLabels:
            k8s:io.kubernetes.pod.namespace: tailscale
            k8s:tailscale.com/parent-resource: ts-proxies
    - toEntities: [world]
      toPorts:
        - ports: [{ port: "443", protocol: TCP }]   # S3 / STS — bounded, see above
```

## Pod security context

Every container the constitution governs carries the same
[baseline]({{< relref "/docs/reference/platform-constitution.md#33-security-context" >}}):
`runAsNonRoot: true`, `readOnlyRootFilesystem: true` where possible,
`allowPrivilegeEscalation: false`, capabilities dropped to `[ALL]`, and
`seccompProfile.type: RuntimeDefault` — mandatory under the `restricted` Pod
Security Standard, and the field most upstream charts leave commented out.
External Secrets' `HelmRelease` (`security/base/external-secrets/`) is a
concrete instance of a chart that segments this per component — the
controller, the webhook, and `certController` each need the restricted
fields restated individually, because a chart's per-component
`securityContext` **replaces** the top-level default rather than merging
with it:

```yaml
securityContext:
  capabilities:
    drop: [ALL]
  readOnlyRootFilesystem: true
  runAsNonRoot: true
  runAsUser: 1000
```

## Supply chain

What runs here is narrower than the phrase usually implies, so it is worth
being precise about which of these block a merge and which only report. A gate
that reports is still useful; a gate that reports while everyone believes it
blocks is worse than none.

| Tool | What it looks at | Blocks a merge? |
|---|---|---|
| `flux schema validate` | Every rendered manifest, with `skipMissingSchemas: false` in `.fluxschema.yml` — an unknown Kind **fails** the build rather than being skipped | **Yes** |
| Polaris | The *rendered* bundle rather than the source tree — the repository holds a handful of raw workloads, the render holds dozens | **Yes** |
| `detect-secrets` | Staged changes locally, and every file in CI's `pre-commit` job, against `.secrets.baseline` | **Yes** |
| Trivy, repository | Filesystem scan (`scan-type: fs`), `CRITICAL,HIGH`, `ignore-unfixed: true` | No — uploads SARIF to GitHub Security |
| Trivy, images | Each image under `container-images/`, after `build-container-images.yml` pushes it, `HIGH,CRITICAL`, `ignore-unfixed: true` | No — uploads SARIF to GitHub Security |
| Checkov | `terraform,secrets` frameworks, `soft_fail: true` | No — advisory |
| TruffleHog | The push range in CI, `--only-verified` | No — reports verified findings |

Two gaps are worth stating plainly rather than leaving a reader to infer them
from the table:

**Only the images this repository builds are scanned, and only after they are
pushed.** The scan reports; it never stops a push or a deploy. Third-party
images pulled by Helm charts are not scanned in CI at all. Harbor is the
registry, and it carries no explicit Trivy configuration in
`tooling/base/harbor/helmrelease-harbor.yaml` — whatever the chart defaults to
is what runs, and nothing here asserts it.

**Checkov never blocks.** `soft_fail: true` means a finding lands in the
GitHub Security tab and the build stays green. It is a reporting tool in this
repository, not a gate, and reading the CI job list without reading its
arguments would give the opposite impression.

## RBAC

Cluster role bindings follow groups sourced from ZITADEL, not individual
users — `security/base/rbac/admin.yaml` binds the `admin` OIDC group to
`cluster-admin` (`security/gcp-0/rbac/admin.yaml` is GKE's equivalent, see
[Per-user RBAC]({{< relref "/docs/platform/security/per-user-rbac.md" >}})).
It is the only binding for humans wider than namespace scope:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: ogenki-admin
subjects:
  - kind: Group
    name: admin
    apiGroup: rbac.authorization.k8s.io
roleRef:
  kind: ClusterRole
  name: cluster-admin
  apiGroup: rbac.authorization.k8s.io
```

Every other service account is scoped to its own namespace — the
constitution's [RBAC rule]({{< relref "/docs/reference/platform-constitution.md#34-rbac" >}}):
least privilege, no `cluster-admin` for workloads.

## IAM

AWS access from a pod is [EKS Pod Identity, never
IRSA]({{< relref "/docs/decisions/0002-eks-pod-identity-over-irsa.md" >}})
— on `gcp-0`, GKE Workload Identity fills the same role —
and every policy is scoped to `xplane-*`-prefixed resources with no deletion
permission on stateful services (S3, IAM, Route53) — see the constitution's
[IAM Conventions]({{< relref "/docs/reference/platform-constitution.md#4-iam-conventions" >}}).
The OpenBao snapshot CronJob is the concrete case that makes the scoping
legible: its Pod Identity role can write to the snapshot S3 bucket, and
nothing else — not Secrets Manager, not any other bucket — which is what
keeps a compromised daily backup pod from also being a path to the recovery
keys that regenerate a root token.
