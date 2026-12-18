---
title: Fork and adapt
weight: 10
description: Every environment-specific value you must change, what you can remove, and the shape of the running cost.
lastVerified: 2026-12-18
---

This repository is a working platform for one AWS account, one GCP project,
one domain and one tailnet. Reusing it means replacing those, and the values are spread across
OpenTofu variables, Terramate globals, and a handful of manifests.

This page enumerates them so you do not have to find them by failing.

**Decide the primary cloud first.** `primary_cloud` in `opentofu/config.tm.hcl`
(today `"gcp"`) picks the one cloud that hosts the identity provider; a cluster
on the other cloud consumes it or is not built at all
([ADR-0027]({{< relref "/docs/decisions/0027-primary-cloud-provider.md" >}})).
Running one cloud only is the cheapest fork: pick that cloud as primary and edit
only its table below, plus the shared rows.

## What you must change

| Value | Currently | Where it lives | Affects |
|---|---|---|---|
| AWS region | `eu-west-3` | `opentofu/config.tm.hcl`, each stack's `variables.tfvars` | Everything |
| Cluster name | `aws-0` | `opentofu/config.tm.hcl` (`eks_cluster_name`), `opentofu/aws/eks/init/variables.tfvars` (`name`) | Cluster, IAM, and the `clusters/<name>/` directory Flux syncs |
| Private domain | `priv.aws.ogenki.io` | `opentofu/aws/network/variables.tfvars` | Route 53 private zone, every internal hostname, the PKI |
| Public domain | `cloud.ogenki.io` | `opentofu/aws/eks/configure/variables.tfvars` (`public_domain_name`), propagated via the flux-system vars ConfigMap | Public certificates and DNS |
| Git repository URL | `github.com/Smana/cloud-native-ref` | `opentofu/config.tm.hcl` (`flux_sync_repository_url`) and `flux_sync_url` in each cloud's `configure/variables.tfvars` | What Flux reconciles — **change this first**, or your cluster syncs someone else's repo |
| Tailscale tailnet | `smainklh@gmail.com` | `opentofu/shared/tailscale/variables.tfvars` (owns the tailnet and its ACL), repeated in each cloud's network stack tfvars | VPN, private gateways, ACL tags |
| Subnet router name | `ogenki` | `opentofu/aws/network/variables.tfvars` | Tailscale device naming |
| OpenBao URL | `bao.priv.aws.ogenki.io` | `opentofu/config.tm.hcl` | PKI and secrets endpoints |
| Secrets Manager paths | `openbao/cloud-native-ref/…`, `certificates/priv.aws.ogenki.io/…` | `opentofu/config.tm.hcl` | Where root token, recovery keys and CA material are stored |
| Identity provider | ZITADEL client ID and `auth.cloud.ogenki.io` | `opentofu/aws/eks/init/variables.tfvars` | Cluster OIDC authentication |
| Tags | `project`, `owner`, `GithubRepo`, `GithubOrg` | `opentofu/aws/network/variables.tfvars`, `opentofu/aws/eks/init/variables.tfvars` | Cost allocation |

Running the GCP side (`gcp-0`) adds its own set, same shape:

| Value | Currently | Where it lives | Affects |
|---|---|---|---|
| GCP project | `ogenki-435905` | `opentofu/gcp/network/variables.tfvars`, `opentofu/gcp/gke/configure/variables.tfvars` | Everything on `gcp-0` |
| Region / zone | `europe-west4` / `europe-west4-a` | `opentofu/gcp/network/variables.tfvars` | Everything on `gcp-0` |
| Cluster name | `gcp-0` | `opentofu/gcp/gke/configure/variables.tfvars` (`cluster_name`) | Cluster and the `clusters/gcp-0/` directory Flux syncs |
| Domains | `priv.gcp.ogenki.io`, `gcp.cloud.ogenki.io` | `opentofu/gcp/network/variables.tfvars`, `opentofu/gcp/gke/configure/variables.tfvars` | Cloud DNS private zone, public certificates |
| Route 53 federation | `route53_public_zone_id`, `route53_role_arn` | `opentofu/gcp/gke/configure/variables.tfvars` — outputs of `opentofu/shared/aws-gcp-federation`, pinned literally | `gcp-0`'s public DNS and certificates (ADR-0019) |
| Flux Git credentials | `flux-github-app` | `opentofu/gcp/gke/configure/variables.tfvars` (`flux_github_app_secret_name`); the secret itself lives in GCP Secret Manager | What Flux on `gcp-0` reconciles |

Three values cross clouds, or reach beyond the platform:

| Value | Currently | Where it lives | Affects |
|---|---|---|---|
| Primary cloud | `gcp` | `opentofu/config.tm.hcl` (`primary_cloud`) and the two `clusters/<cluster>/security/zitadel.yaml` suspends; `./scripts/ci/validate-idp-topology.sh` fails if they disagree | Which cluster hosts ZITADEL ([Migrate the identity provider]({{< relref "/docs/guides/migrate-the-identity-provider.md" >}})) |
| Vertex AI federation | `vertex_federation_enabled = true` | `opentofu/shared/aws-gcp-federation/variables.tfvars`, plus `gcp_project_id` and `gcp_vertex_wif_audience` in `opentofu/aws/eks/configure/variables.tfvars` | Gemini for `aws-0`'s model gateway. **Turn it off on an AWS-only fork**: on, every deploy needs Google credentials ([ADR-0063]({{< relref "/docs/decisions/0063-aws-to-gcp-workload-identity-federation.md" >}})) |
| Agent factory fence | `factory: gcp-0` | `.github/agent-factory.yaml` | Which cluster's [Maku](https://maku.build) factory may act on the repository. Delete the file if you run no factory |

One value is not in Git at all and must exist before Stage 2 of the cluster
deploy: the **GitHub App secret** in AWS Secrets Manager (`github/flux-app` by
default; `gcp-0` reads its own copy from GCP Secret Manager) — see
[Prerequisites]({{< relref "/docs/get-started/prerequisites.md" >}}). The
`variables.tfvars` files above are all committed — edit them rather than
creating them.

{{< callout type="warning" >}}
Search for the current domain across the repository before deploying. Several
manifests carry hostnames directly rather than through a variable, and a
missed one produces a certificate for a domain you do not own.
{{< /callout >}}

## What you can remove

None of these are required for a working platform:

| Component | Where | Note |
|---|---|---|
| AI platform (serving, AI gateway, [Maku](https://maku.build)) | `clusters/<cluster>/{ai-gateway,agent-platform,llm-platform}.yaml`, `opentofu/aws/llm-platform/` | Its manifests come from [ai-native-ref](https://airef.ogenki.io/docs/get-started/), not this repository. `ai-gateway` and `agent-platform` are unsuspended on both clusters (Maku's factory runs on `gcp-0`) and need their provider keys ([gateways](https://airef.ogenki.io/docs/how-it-works/gateways/)); set `spec.suspend: true` on them to turn the layer off. GPU serving is already off behind its own gates. See [AI Platform]({{< relref "/docs/platform/ai-platform/_index.md" >}}) |
| App Wizard | `apps/platform/app-wizard/` | Self-service UI; the `App` claim works without it |
| RunLore | `observability/base/runlore/`, `observability/gcp-0/runlore/` (wired via `observability/gcp-0/kustomization.yaml`), `security/base/epis/runlore.yaml`, `observability/base/grafana-operator/{dashboards,folders}/runlore.yaml`, `observability/base/victoria-metrics-k8s-stack/vmrules/runlore.yaml` | SRE agent; needs its own credentials |
| Demo applications | `apps/demo/` | Reference claims |
| Self-hosted GitHub runners | `tooling/base/gha-runners/`, commented out of `tooling/aws-0/kustomization.yaml` | Disabled by default |

## The minimum viable subset

To get a reconciling platform with private access and TLS, you need:

1. **Network** — VPC, subnets, Route 53 private zone, Tailscale subnet router
2. **OpenBao** — the PKI that issues every internal certificate
3. **EKS** — both stages: the cluster, then Cilium and Flux
4. **Security** — External Secrets and cert-manager
5. **Infrastructure** — Cilium Gateway API resources and ExternalDNS

The GCP equivalent is the same shape: `opentofu/gcp/network`,
`opentofu/gcp/openbao`, `opentofu/gcp/gke` (both stages), then the
`security/gcp-0` and `infrastructure/gcp-0` overlays.

Observability, the developer platform and applications are all additive from
there. Dropping Crossplane means dropping the `App` composition and writing
Deployments by hand, which removes most of the reason to use this repository.

## What it costs to run

Measured figures for the committed configuration, and which lines are worth
attacking, are in [What it costs]({{< relref "/docs/get-started/costs.md" >}}).
They vary by region and usage; the drivers, roughly in order:

- **EKS / GKE control plane** — flat hourly charge per cluster, one each if
  you run both clouds
- **Compute** — the bootstrap node group plus whatever Karpenter (AWS) or
  Node Auto-Provisioning (GCP) provisions. The largest and most variable
  line; SPOT capacity is used where possible
- **NAT gateway / Cloud NAT** — hourly plus per-GB processing, and easy to
  underestimate
- **OpenBao instances** — small, always-on VMs
- **Load balancers** — one per gateway
- **S3 / GCS, Route 53, Secrets Manager, KMS** — small but non-zero
- **GPU capacity** — only if you enable the LLM platform, and by far the
  largest cost if you do

Use the cloud pricing calculators for your region rather than trusting any
number written down in a repository.

## Where to start

Once the values above are yours, follow
[Get Started]({{< relref "/docs/get-started/_index.md" >}}) — it deploys the
three stages in order.
