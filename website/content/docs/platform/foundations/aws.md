---
title: AWS
weight: 20
description: The six OpenTofu stacks that implement the three-stage model on AWS, and why EKS bootstrap needs two of them.
lastVerified: 2026-12-18
---

AWS instantiates the [three-stage model]({{< relref "/docs/platform/foundations/_index.md" >}})
as six OpenTofu stacks. Each stack's `stack.tm.hcl` declares the stacks it
runs `after`, so Terramate always applies them in this order even when one
command spans several:

| Stack | Model stage | Owns |
|---|---|---|
| `opentofu/aws/network/` | Network | VPC across three AZs, pod subnets on a secondary CIDR for Cilium ENI prefix delegation, a Route53 private zone, the Tailscale subnet router |
| `opentofu/aws/openbao/lineage/` | Security | Multi-region seal key, snapshot bucket, CI drill role. **Persistent** — never destroyed by the default `destroy` |
| `opentofu/aws/openbao/cluster/` | Security | OpenBao on EC2 with KMS auto-unseal. Ships as `mode = "dev"` — a single Raft node; `mode = "ha"` builds the five-node Raft cluster on a mix of on-demand and SPOT with RAID-0 NVMe |
| `opentofu/aws/openbao/management/` | Security | The three-tier PKI (root → intermediate → leaf), the `lineage/` marker mount, policies, and the rehydrate step. **Persistent**, for the same reason as the lineage stack |
| `opentofu/aws/eks/init/` | Kubernetes (Stage 1) | The EKS cluster, managed node groups, bootstrap addons, IAM (Crossplane, Cilium ENI, EBS CSI, Karpenter), the FIS template that rehearses an agent-run spot interruption |
| `opentofu/aws/eks/configure/` | Kubernetes (Stage 2) | Gateway API CRDs, Cilium, Flux Operator + Instance, the `flux-system` namespace and secret, the `eks-aws-0-vars` ConfigMap, the `gp3` StorageClass, the cluster's OpenBao JWT auth mount |

Prerequisites (accounts, tools, `mise install`) are not repeated here — see
[Prerequisites]({{< relref "/docs/get-started/prerequisites.md" >}}). For the
deploy commands themselves, see [Get Started → AWS]({{< relref "/docs/get-started/aws/_index.md" >}}).

## Why EKS bootstrap is two OpenTofu stacks

This is the single most important mechanical detail in AWS foundations. A
Kubernetes cluster and the Cilium/Flux Helm releases running inside it cannot
be created by the same `tofu apply`, because of how the Helm provider is
configured — not by design choice, but by a real OpenTofu constraint.

**Stage 1** (`opentofu/aws/eks/init/`) creates the EKS cluster with `terraform-aws-modules/eks/aws`,
plus a temporary bootstrap CNI: VPC-CNI and kube-proxy get the nodes to
`Ready` quickly, CoreDNS and the EBS CSI driver come up behind them, and the
EKS Pod Identity Agent runs from the start (it's needed permanently, not
just for bootstrap). It also creates the IAM roles Crossplane, Cilium and
Karpenter run as.

**Stage 2** (`opentofu/aws/eks/configure/`) is a separate OpenTofu root module in
its own directory. Its providers are configured like this:

```hcl
provider "helm" {
  kubernetes = {
    host                   = data.aws_eks_cluster.this.endpoint
    cluster_ca_certificate = base64decode(data.aws_eks_cluster.this.certificate_authority[0].data)
    # ...
  }
}
```

`data.aws_eks_cluster.this` is a **data source** — it reads a cluster that
already exists in AWS at plan time. OpenTofu (like Terraform) cannot
configure a provider from an attribute of a resource the same configuration
is about to create; the provider graph has to resolve before the resource
graph does. So the Cilium and Flux `helm_release`s can't live in Stage 1
alongside the `aws_eks_cluster` resource that produces the endpoint they'd
need — they have to live in a second root module that reads the
already-created cluster back out with a data source. That constraint is the
entire reason this is two OpenTofu stacks and not one.

With the cluster reachable, Stage 2 runs in order: apply the Gateway API CRDs
(Cilium's gateway controller needs them at start), patch the `aws-node`
(VPC-CNI) DaemonSet's `nodeSelector` so it schedules on no nodes, install
Cilium (which also replaces kube-proxy — see
[WireGuard is load-bearing]({{< relref "/docs/platform/networking/cilium.md#wireguard-is-load-bearing-not-an-optimisation" >}})
for the requirement this mode carries), patch out the `kube-proxy`
DaemonSet the same way, then install the Flux Operator and a `FluxInstance`
pointed at this repository — the point at which the cluster starts
reconciling everything under [GitOps]({{< relref "/docs/platform/gitops/_index.md" >}})
on its own. DaemonSets are patched rather than the EKS addons deleted so the
whole stage stays declarative, with no `local-exec` step.

One command runs both: the `deploy` script in
`opentofu/aws/eks/init/workflows.tm.hcl` chains four jobs.

| Job | Does |
|---|---|
| `stage1-infrastructure` | Applies `eks/init` |
| `stage2-cilium-and-flux` | `cd`s into `../configure`, fetches the OpenBao CA, adopts a JWT mount restored from a snapshot, then applies |
| `stage3-recycle-bootstrap-nodes` | Recycles any bootstrap node whose ENIs predate Cilium |
| `stage4-oidc-clients` | Waits for Flux, then registers the cluster's ZITADEL OIDC clients when it hosts the identity provider |

The third job matters more than it looks.
Those nodes would otherwise keep a permanent ceiling of roughly 42 pod IPs,
where a Karpenter node's `maxPods` limit of 100 pods binds long before its IP
supply does. The job is idempotent — a no-op on every deploy after the first —
and the full mechanics are on
[Cilium → IPAM]({{< relref "/docs/platform/networking/cilium.md#ipam-prefix-delegation-on-the-secondary-cidr" >}}).

## Reaching GCP from aws-0

Two cross-cloud needs end on this cluster, both keyless:

- **Public DNS stays in Route 53**, so nothing on AWS federates for it; it is
  `gcp-0` that assumes an AWS role ([ADR-0019](../../decisions/0019-cross-cloud-dns-federation.md)).
- **Gemini on Vertex AI** for the AI platform's model gateway. `eks/configure`
  writes `gcp_project_id` and `gcp_vertex_wif_audience` into `eks-aws-0-vars`.
  Both variables default to empty, which leaves the gateway with no Google
  identity; this repository's `variables.tfvars` sets them. The GCP side is
  `vertex_federation_enabled` in `opentofu/shared/aws-gcp-federation`, on in the
  committed `variables.tfvars` (an AWS-only fork turns it off,
  [Get started on AWS]({{< relref "/docs/get-started/aws/_index.md" >}}))
  ([ADR-0063]({{< relref "/docs/decisions/0063-aws-to-gcp-workload-identity-federation.md" >}}),
  [Cloud support]({{< relref "/docs/platform/foundations/cloud-support.md#vertex-ai-for-the-agent-platform" >}})).

## The OpenBao cluster stack

`opentofu/aws/openbao/cluster/` has two shapes, chosen by one variable. **The
committed configuration is the smaller one** — `variables.tfvars` sets
`mode = "dev"`, and that is what a `terramate script run deploy` gives you
unless you change it.

| | `mode = "dev"` (committed) | `mode = "ha"` |
|---|---|---|
| Nodes | 1 | 5 |
| Storage backend | Raft, single node, on the root volume | Raft, with `retry_join` auto-discovery by tag |
| Instances | `t3.micro`, on-demand | 3 on-demand (quorum majority) + 2 ~95% SPOT, mixed-instances policy (`t3.small`/`t3.medium`) |
| Data volume | gp3 root volume | RAID-0 over instance-store NVMe |
| Unseal | KMS auto-unseal, key from the lineage stack | same |

So the default posture is a single Raft node whose data and server TLS
private key both sit on one encrypted gp3 root volume — and whose data is
rebuilt from the lineage's newest snapshot on every deploy. It is enough to
exercise every path this documentation describes, and it is not highly
available — a Raft-only command like `bao operator raft list-peers` has
nothing to talk to.

In `ha` mode, an interrupted SPOT node comes back from a different pool and
rejoins automatically, and KMS auto-unseal means it does so without a manual
`bao operator unseal`. The two mixed-instances overrides (`t3.small`,
`t3.medium`) carry no `weighted_capacity` at all — the ASG reads
`desired_capacity` in capacity units directly, so leaving it unset is what
makes five mean five nodes regardless of which pool wins (unequal weights
were the previous, removed approach, and made the quorum size depend on
pricing). Three of the five are pinned on-demand to hold the quorum
majority; only the two above that base float on SPOT.

Neither shape is a production posture. The cluster is torn down and
reprovisioned on every platform test, which is what `dev` mode is priced for
and what the mostly-SPOT, RAID-0-with-no-redundancy choices in `ha` mode
are priced for. `opentofu/aws/openbao/management/`
then layers the three-tier PKI, the policies the per-cluster JWT roles bind,
and the rehydrate step on top of the running cluster — see
`opentofu/aws/openbao/cluster/README.md` and
`opentofu/aws/openbao/management/README.md` for the operational detail (unseal
keys, machine auth, backup and restore).
