---
title: Cloud support
linkTitle: Cloud support
weight: 5
description: What runs on AWS, what runs on GCP, which managed service stands in for which, and the decisions that made the two lanes differ.
lastVerified: 2026-12-18
---

The platform runs on **two clouds**: `aws-0` on EKS and `gcp-0` on GKE Standard.
**`gcp-0` is the live cluster and GCP the primary cloud** (`primary_cloud = "gcp"` in
`opentofu/config.tm.hcl`, [ADR-0027](../../decisions/0027-primary-cloud-provider.md)): it hosts
ZITADEL and the [Maku](https://maku.build) factory that works on this repository. `aws-0` is torn
down; its Git state is kept and rebuilds it. The two lanes are not one abstraction with two backends. They are two implementations of
the same three-stage model, sharing every Kubernetes-layer component and
diverging exactly where the clouds themselves diverge.

This page is the map of that divergence: what each cloud uses, where the two
deliberately meet, and what is still missing on GCP.

## Status at a glance

{{< callout type="info" >}}
Both lanes deploy from the same repository and the same Flux tree. Neither is a
fork, and neither is simulated — every row below was exercised on a live cluster
and torn down afterwards.
{{< /callout >}}

| Layer | `aws-0` | `gcp-0` |
|---|---|---|
| Network stack | ✅ `opentofu/aws/network` | ✅ `opentofu/gcp/network` |
| Secrets / PKI stack | ✅ `opentofu/aws/openbao/{cluster,management}` | ✅ `opentofu/gcp/openbao/{cluster,management}` |
| Kubernetes stack | ✅ `opentofu/aws/eks/{init,configure}` | ✅ `opentofu/gcp/gke/{init,configure}` |
| Namespaces · CRDs · Flux | ✅ | ✅ |
| Crossplane | ✅ `provider-aws` | ✅ `provider-gcp` |
| Security (cert-manager, ESO, Kyverno, Tailscale) | ✅ | ✅ |
| Infrastructure (Cilium, Gateway API, external-dns) | ✅ | ✅ |
| Observability (VictoriaMetrics, Grafana, RunLore) | ✅ | ✅ same stack |
| Tooling (Harbor) | ✅ | ✅ Harbor on GCS with Workload Identity |
| Applications | ✅ | ✅ podinfo · basic · App Wizard · image-gallery (GCS through Workload Identity) |
| [AI platform]({{< relref "/docs/platform/ai-platform" >}}): AI gateway, Maku | ✅ live — Maku's factory for this repository runs here | ✅ fenced out of this repository |
| Gemini on Vertex AI for the model gateway | ✅ through Workload Identity Federation, opt-in | ✅ through Workload Identity |
| AI platform: GPU serving | ⏸️ opt-in, suspended | ⏸️ opt-in, suspended |
| Flux extras (alerts, dashboards) | ✅ | ✅ minus `flux-previews` |
| Tooling (Headlamp, Homepage, PEV2) | ✅ | ✅ Headlamp behind its token-exchange proxy ([ADR-0026](../../decisions/0026-headlamp-auth-proxy-on-gke.md)) |

One nuance in the Infrastructure row: Cilium itself is OpenTofu-owned on both
clouds (Stage 2 of the Kubernetes stack), not Flux-managed. What Flux adds on
both is `infrastructure/base/cilium`: the Hubble UI route, dashboards, VMRules
and scrape configs.

## Matching managed services

The Kubernetes layer is identical on both clouds — same Cilium, same Flux, same
OpenBao, same VictoriaMetrics, same Gateway API. Everything below is the layer
where a cloud's own service is unavoidable, and what stands in for what.

### Compute and networking

| Concern | AWS | GCP | Notes |
|---|---|---|---|
| Managed Kubernetes | EKS | GKE Standard | Standard, not Autopilot — Autopilot forbids the DaemonSet privileges Cilium needs ([ADR-0005](../../decisions/0005-gke-standard-self-managed-cilium.md)) |
| CNI | Cilium (replaces VPC-CNI) | Cilium (displaces GKE's) | Same chart, same version, both self-managed ([ADR-0009](../../decisions/0009-cilium-over-vpc-cni.md)) |
| Node autoscaling | Karpenter | Node Auto-Provisioning + ComputeClass | ([ADR-0006](../../decisions/0006-nap-computeclass-over-karpenter.md)) |
| Node OS | Bottlerocket | Container-Optimized OS (`cos_containerd`) | |
| Load balancer | ELB / NLB | Google Cloud Load Balancing | Both fronted by Gateway API, not consumed directly |
| Private access | Tailscale subnet router | Tailscale subnet router | One tailnet spans both clouds — `opentofu/shared/tailscale` |
| Encryption in transit | Cilium WireGuard | not required | The WireGuard workaround is an AWS prefix-delegation issue; GKE does not hit it |

### Storage

| Concern | AWS | GCP | Notes |
|---|---|---|---|
| Block storage class | `gp3` (EBS) | `standard-rwo` (pd-balanced) | Supplied to manifests as `${storage_class}` — no PVC hardcodes either |
| Object storage | S3 | Cloud Storage | |
| Model weights (LLM) | Amazon S3 Files | Cloud Storage FUSE CSI | ([ADR-0004](https://airef.ogenki.io/docs/decisions/0004-amazon-s3-files-for-model-weights-storage/), [ADR-0021](https://airef.ogenki.io/docs/decisions/0021-gcs-fuse-for-model-weights-on-gcp/)) |
| Registry storage | Harbor → S3 driver | Harbor → GCS driver | Harbor itself is self-hosted on both ([ADR-0020](../../decisions/0020-harbor-gcs-workload-identity.md)) |
| OpenTofu state | S3 bucket | GCS bucket, dedicated project | Deliberately *not* shared ([ADR-0018](../../decisions/0018-per-cloud-opentofu-state.md)) |

### Identity and secrets

| Concern | AWS | GCP | Notes |
|---|---|---|---|
| Workload identity | EKS Pod Identity | GKE Workload Identity Federation | Never IRSA, never a static key ([ADR-0002](../../decisions/0002-eks-pod-identity-over-irsa.md)) |
| Crossplane claim | `EPI` | `GCPWorkloadIdentity` | Cloud-shaped on purpose ([ADR-0007](../../decisions/0007-cloud-abstraction-boundaries.md)) |
| Bootstrap secret store | AWS Secrets Manager | Google Secret Manager | Read at apply time by the cluster stack |
| Runtime secret store (ESO) | AWS Secrets Manager | GCP Secret Manager | The one `ClusterSecretStore` every ExternalSecret reads ([ADR-0025]({{< relref "/docs/decisions/0025-cloud-managed-secret-stores.md" >}})) |
| Private PKI | OpenBao | OpenBao | Same PKI model, one instance per cloud |
| OpenBao auto-unseal | AWS KMS | Cloud KMS | |

### DNS and certificates

This is the one place the two clouds are deliberately *not* symmetric, and the
asymmetry is the point.

| Concern | AWS | GCP |
|---|---|---|
| Private zone | Route 53 private hosted zone — `priv.aws.ogenki.io` | **Cloud DNS** private zone — `priv.gcp.ogenki.io` |
| Public zone | Route 53 — `cloud.ogenki.io` | **Route 53**, via AWS IAM OIDC federation |
| external-dns (private) | `provider: aws` | `provider: google` |
| external-dns (public) | `provider: aws` | `provider: aws` — a second instance |
| Public certificate issuance | Let's Encrypt DNS-01 → Route 53 | Let's Encrypt DNS-01 → Route 53, federated |

**Private DNS is native on each cloud. Only the public zone is centralised** —
and only because `cloud.ogenki.io` is a Route 53 zone this repository does not
manage, while Let's Encrypt must resolve `_acme-challenge` publicly to issue a
certificate. Delegating a subdomain to Cloud DNS or moving the zone were both
considered and rejected; what made federation acceptable is that it needs **no
static AWS credential** on GCP — cert-manager and external-dns assume an AWS
role using a projected Kubernetes ServiceAccount token, the same
identity-by-token model both clouds already use internally. The full argument,
including what the dependency costs, is in
[ADR-0019](../../decisions/0019-cross-cloud-dns-federation.md).

### Data services

Neither cloud's managed database is used. PostgreSQL is CloudNativePG and
key/value is Valkey — both self-hosted, both driven by a Crossplane claim, and
both now work on either cloud:

| Claim | AWS | GCP |
|---|---|---|
| `SQLInstance` (PostgreSQL) | ✅ CloudNativePG, barman backups to S3 | ✅ CloudNativePG, barman backups to Cloud Storage |
| `KVStore` (Valkey) | ✅ | ✅ cloud-neutral Composition — no cloud resources, so it works unchanged |

`SQLInstance` was the last claim to reach GCP, and until
crossplane-configuration v0.4.0 its GCP Composition was a deliberate dead-end —
it failed evaluation rather than composing nothing, so a claim said why instead
of hanging `Ready=Unknown`. That was consistent with
[ADR-0007](../../decisions/0007-cloud-abstraction-boundaries.md): a claim that
cannot be honoured should say so at reconcile time.

It is a real implementation now. Both clouds render from the same KCL module,
differing in where barman writes (`gs://` with `googleCredentials.gkeEnvironment`
rather than `s3://` with `s3Credentials.inheritFromIAMRole`) and in the identity
that writes — one `GCPWorkloadIdentity`, bucket-scoped, in place of four AWS IAM
resources. The CloudNativePG operator runs on both clouds; `gcp-0` pulls the same
whole base directory `aws-0` does (`infrastructure/gcp-0/cloudnative-pg/`
references `../../base/cloudnative-pg` plus its own `gcs-bucket.yaml`) — including
the base's three Grafana dashboards, since both of their preconditions hold on
`gcp-0` too: `crds/base` installs the `GrafanaDashboard` CRD, and
`clusters/gcp-0/observability/observability-grafana-operator.yaml` runs the
operator that reconciles it.

## Decisions that shaped the split

Seven records carry the multicloud reasoning. Read in this order they explain
why the platform looks the way it does on a second cloud:

{{< cards >}}
  {{< card link="/docs/decisions/0007-cloud-abstraction-boundaries/" title="ADR-0007 · Cloud abstraction boundaries" subtitle="Where the platform refuses to pretend two clouds are one. An API that only looks neutral produces worse errors than one that is honestly cloud-shaped." >}}
  {{< card link="/docs/decisions/0005-gke-standard-self-managed-cilium/" title="ADR-0005 · GKE Standard, self-managed Cilium" subtitle="Autopilot cannot run the CNI this platform is built on, so Standard it is." >}}
  {{< card link="/docs/decisions/0006-nap-computeclass-over-karpenter/" title="ADR-0006 · ComputeClass over Karpenter" subtitle="Karpenter's GCP provider was not credible; NAP is the native equivalent." >}}
  {{< card link="/docs/decisions/0017-multi-cloud-dns-naming/" title="ADR-0017 · Multi-cloud DNS naming" subtitle="Public names carry no cloud label; private names are pinned per cloud." >}}
  {{< card link="/docs/decisions/0019-cross-cloud-dns-federation/" title="ADR-0019 · Cross-cloud DNS federation" subtitle="GKE reaches Route 53 with a projected token, not an access key." >}}
  {{< card link="/docs/decisions/0018-per-cloud-opentofu-state/" title="ADR-0018 · Per-cloud OpenTofu state" subtitle="Each cloud's state lives in its own cloud, so a teardown needs one set of credentials." >}}
  {{< card link="/docs/decisions/0020-harbor-gcs-workload-identity/" title="ADR-0020 · Harbor on GCS with Workload Identity" subtitle="A chart limitation forces static keys on AWS but not on GCP — the asymmetry is upstream's, not ours." >}}
{{< /cards >}}

## The shared layer

Two things belong to neither cloud and are provisioned once:

- **`opentofu/shared/tailscale`** — one tailnet, both clusters. Its state stays
  in S3 precisely because the tailnet is not a GCP resource or an AWS one.
- **`opentofu/shared/aws-gcp-federation`** — every trust between the two
  clouds, in both directions, none of them a static key:

  | Trust | Direction | Lets |
  |---|---|---|
  | AWS IAM OIDC provider on the GKE issuer | GCP → AWS | cert-manager and external-dns on `gcp-0` change records in the Route 53 public zone (the DNS row above) |
  | Standby seal role | GCP → AWS | a standby OpenBao on GCP use the AWS seal key |
  | Snapshot mirror role | GCP → AWS | Storage Transfer mirror the AWS OpenBao snapshot bucket |
  | Workload Identity pool `aws-workloads` | AWS → GCP | `aws-0`'s model gateway call Vertex AI (below) |

### Vertex AI for the agent platform

Maku's model gateway calls Gemini on Vertex AI from either cluster, with no
Google key anywhere. Both lanes end on the same custom role,
`xplane_vertex_predict` plus its generation suffix (`aiplatform.endpoints.predict`
only), created by `opentofu/gcp/gke/init`.

```mermaid
flowchart LR
  subgraph gcp["gcp-0"]
    gw1["model gateway"] -->|"GKE Workload Identity"| r
  end
  subgraph aws["aws-0"]
    gw2["model gateway"] --> side["loopback sidecar<br/>Pod Identity in IMDS shape"]
    side -->|"role xplane-model-gateway-iam-role"| pool["WIF pool aws-workloads<br/>type AWS"]
  end
  pool --> r["custom role xplane_vertex_predict<br/>aiplatform.endpoints.predict"]
  r --> vx["Vertex AI · Gemini"]
```

| Cluster | How | Switch | Reaches the AI layer as |
|---|---|---|---|
| `gcp-0` | A `GCPWorkloadIdentity` claim requests the role | always on | `gcp_vertex_predict_role` in `gke-gcp-0-vars` |
| `aws-0` | The pool trusts only the gateway's EKS Pod Identity role; a sidecar on `127.0.0.1` hands its session to Google's client library, which cannot read Pod Identity itself ([ADR-0063]({{< relref "/docs/decisions/0063-aws-to-gcp-workload-identity-federation.md" >}})) | `vertex_federation_enabled` in `opentofu/shared/aws-gcp-federation`: the variable defaults to off, so an AWS-only fork needs no Google credentials; this repository's `variables.tfvars` turns it on | `gcp_project_id` and `gcp_vertex_wif_audience` in `eks-aws-0-vars`, set in `opentofu/aws/eks/configure` from the federation stack's `vertex_wif_audience` output; empty leaves the gateway without Google access |

GCP reserves a deleted custom role's ID for 37 days, so `gke/init` never
deletes its custom roles on teardown: it drops them from state, and every deploy
adopts them again (`scripts/ops/gcp/adopt-custom-roles.sh`).

## Known gaps

`gcp-0` runs the same layers as `aws-0`. Three components are excluded, and
none of them is a gap.

### Excluded by design, not missing

- **`flux-previews`** — PR preview environments. Running them on both clusters
  would double-provision every preview and both would write the same public DNS
  records. Previews belong to one cluster by nature. (It also hardcodes
  `cluster_name: aws-0` while living in the shared `flux/` tree, which is worth
  fixing regardless.)
- **`karpenter` / `karpenter-nodepools`** — GCP uses Node Auto-Provisioning with
  ComputeClasses instead ([ADR-0006](../../decisions/0006-nap-computeclass-over-karpenter.md)).
- **`eks-pod-identities`** — `GCPWorkloadIdentity` is the counterpart, a
  different Kind rather than a second Composition
  ([ADR-0002](../../decisions/0002-eks-pod-identity-over-irsa.md)).

### Ported, with one overlay

The barman plugin that backs up `SQLInstance` claims ships a
`CiliumNetworkPolicy` whose egress is a `toFQDNs` allowlist of S3 endpoints.
On `gcp-0`, `infrastructure/gcp-0/cloudnative-pg-barman-plugin/` reuses the base
and replaces only that allowlist with Cloud Storage, so Harbor's database backs
up to `${project_id}-ogenki-cnpg-backups` there.

### Needs a human, on both clouds

Two ExternalSecrets read from the cloud's managed secret store and nothing
seeds them — `./scripts/provision/secret-store.sh check --cloud gcp` (or `aws`) lists
what is missing, and its `seed` command creates the generatable ones:

- Harbor's admin and Valkey passwords, at `harbor-admin-password`
- Flux's Slack token — the key named in `flux/notifications/externalsecret-flux-slack-app.yaml`

Until they exist, Harbor waits on its secret and Flux alerts are dropped.
Reconciliation itself is unaffected.

None of the above are cloud-abstraction failures. The shared layer reconciles
identically on both clouds; what is left is secrets to seed.

## One identity provider, or two? — settled

ZITADEL is exposed at `auth.${public_domain_name}`, and that variable is
per-cluster — `cloud.ogenki.io` on `aws-0`, `gcp.cloud.ogenki.io` on `gcp-0` —
so there is no DNS collision either way.

[ADR-0022](../../decisions/0022-single-identity-provider-across-clouds.md) first
made ZITADEL a singleton on `aws-0`, reachable across the cloud boundary.
[ADR-0024](../../decisions/0024-identity-provider-per-cloud.md) superseded it:
the IdP is now a **per-cloud deployable component**, so a GCP-only platform can
authenticate without an AWS cluster running. It is still one directory, hosted
on the primary cloud. Only public DNS stays AWS-owned
([ADR-0019](../../decisions/0019-cross-cloud-dns-federation.md)).

`gcp-0` does **not** take that opt-out today: AWS is the primary
cloud ([ADR-0027](../../decisions/0027-primary-cloud-provider.md)) and `aws-0`
hosts the one instance, restored from the `zitadel-pre-destroy` alias, while
`gcp-0` consumes it. The opt-out exists for a GCP-only platform, where the
singleton relocates rather than being duplicated — two clouds each running a
directory is ruled out, since a grant means nothing without knowing which
directory issued it.

Placement has two halves, and only one of them is typed:

| Gate | Where | Value today |
|---|---|---|
| 1 · which URL consumers read | `deploy_identity_provider`, **derived** from `primary_cloud` in `opentofu/config.tm.hcl` | `false` on `gcp-0` |
| 2 · whether an instance runs | `spec.suspend` in `clusters/gcp-0/security/zitadel.yaml` | `true` (`aws-0`: `false`) |

Gate 1 cannot disagree with the declaration, because it is the declaration.
Gate 2 is committed Flux state — Flux never reads Terramate globals — so it is
verified instead, by `./scripts/ci/validate-idp-topology.sh` in CI. Changing which
cloud hosts is a [migration]({{< relref "/docs/guides/migrate-the-identity-provider.md" >}}),
not a toggle: the database seed, admin credential and OIDC clients travel with
it.

## Adding a third cloud

The mechanics of extending this — which values are cloud-neutral, which are
per-cluster, and what a new lane must supply — are in
[Guides → Add a cloud provider]({{< relref "/docs/guides/add-a-cloud-provider.md" >}}).
