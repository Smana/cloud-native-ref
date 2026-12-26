---
title: Decisions
weight: 60
description: Architecture decision records — what was chosen, and what it was chosen over.
lastVerified: 2026-12-26
---

Architecture decision records for the choices that would otherwise need
re-litigating every time someone asks "why not X instead?" — what was chosen,
what it was chosen over, and the trade-off that made the difference.

An ADR records the "why" behind a decision, not just the "what": the context
that forced a choice, the options considered, and the consequences accepted.
Specs MUST comply with the [platform constitution]({{< relref "/docs/reference/platform-constitution.md" >}})
and MAY reference an ADR for context on a technology choice; a constitution
amendment requires an ADR to document the change.

## The principles behind the picks

**Prefer the boring option, except where boring means unsupported.** Most
choices here are conventional. The exceptions are deliberate, and each has a
record below.

**Prefer an operator with a CRD to a Helm chart with a values file.** A CRD is
an API that other things can compose against; a values file is a configuration
blob that only its own chart understands.

**Prefer open source without a licence cliff.** Several records below are about
avoiding a rug-pull rather than about technical merit.

**Pay for a choice once.** Where a component is load-bearing it is worth being
deliberate; where it is replaceable it is not worth agonising over.

## When a choice needs a record

A technology choice with a rejected alternative requires an ADR before merge.
If you can name what it was chosen over, write the record. If nothing credible
competed, it is an installation and not a decision — say so in the pull request
rather than leaving it unsaid. Version bumps, chart-value changes and
single-file fixes never need one.

## The records

Records marked ↗ live elsewhere, numbers unchanged. Model serving and the
host integration (0003, 0004, 0021, 0046, 0050, 0054, 0057) moved with the AI platform to
[airef.ogenki.io](https://airef.ogenki.io/docs/decisions/)
([ADR-0057](https://airef.ogenki.io/docs/decisions/0057-ai-platform-own-repository/)). Maku's own
product records (0041 to 0045, 0048, 0049, 0051, 0053, 0056 and later) live on
[maku.build](https://maku.build/docs/decisions/), where new Maku records are numbered. Records
about this platform, including how it hosts Maku in the cloud, stay here.

| ADR | Title | Status | Date |
|-----|-------|--------|------|
| [0001]({{< relref "/docs/decisions/0001-use-kcl-for-crossplane-compositions.md" >}}) | Use KCL for Crossplane Compositions | Accepted | 2024-09-29 |
| [0002]({{< relref "/docs/decisions/0002-eks-pod-identity-over-irsa.md" >}}) | Use EKS Pod Identity over IRSA | Accepted | 2024-04-15 |
| [0003 ↗](https://airef.ogenki.io/docs/decisions/0003-vllm-production-stack-over-kserve/) | Use vLLM Production Stack over KServe + llm-d for v1 LLM Platform | Accepted | 2026-04-30 |
| [0004 ↗](https://airef.ogenki.io/docs/decisions/0004-amazon-s3-files-for-model-weights-storage/) | Use Amazon S3 Files for LLM Model Weights Storage | Accepted | 2026-05-01 |
| [0005]({{< relref "/docs/decisions/0005-gke-standard-self-managed-cilium.md" >}}) | GKE Standard with self-managed Cilium (not Dataplane V2, not Autopilot) | Accepted | 2026-08-18 |
| [0006]({{< relref "/docs/decisions/0006-nap-computeclass-over-karpenter.md" >}}) | GKE node auto-provisioning (ComputeClass) over Karpenter on GCP | Accepted | 2026-08-18 |
| [0007]({{< relref "/docs/decisions/0007-cloud-abstraction-boundaries.md" >}}) | Cloud abstraction boundaries — cloud-shaped platform APIs, neutral developer APIs | Accepted | 2026-08-18 |
| [0008]({{< relref "/docs/decisions/0008-flux-over-argocd.md" >}}) | Use Flux for GitOps reconciliation | Accepted | 2026-08-21 |
| [0009]({{< relref "/docs/decisions/0009-cilium-over-vpc-cni.md" >}}) | Use Cilium instead of the AWS VPC CNI | Accepted | 2026-08-21 |
| [0010]({{< relref "/docs/decisions/0010-victoriametrics-over-prometheus.md" >}}) | Use VictoriaMetrics rather than Prometheus | Accepted | 2026-08-21 |
| [0011]({{< relref "/docs/decisions/0011-openbao-over-vault.md" >}}) | Use OpenBao rather than HashiCorp Vault | Accepted | 2026-08-21 |
| [0012]({{< relref "/docs/decisions/0012-crossplane-and-opentofu.md" >}}) | Use Crossplane and OpenTofu, split at the Kubernetes boundary | Accepted | 2026-08-21 |
| [0013]({{< relref "/docs/decisions/0013-tailscale-over-bastion.md" >}}) | Use Tailscale for private access rather than a bastion | Accepted | 2026-08-21 |
| [0014]({{< relref "/docs/decisions/0014-opentofu-over-terraform.md" >}}) | Use OpenTofu rather than Terraform | Accepted | 2026-08-21 |
| [0015]({{< relref "/docs/decisions/0015-gateway-api-over-ingress-nginx.md" >}}) | Use Gateway API rather than Ingress | Accepted | 2026-08-21 |
| [0016]({{< relref "/docs/decisions/0016-kyverno-over-gatekeeper.md" >}}) | Use Kyverno for admission policy | Accepted | 2026-08-21 |
| [0017]({{< relref "/docs/decisions/0017-multi-cloud-dns-naming.md" >}}) | Multi-cloud DNS naming — cloud-agnostic public, cloud-pinned private | Accepted | 2026-08-23 |
| [0018]({{< relref "/docs/decisions/0018-per-cloud-opentofu-state.md" >}}) | Per-cloud OpenTofu state — GCP state in GCS, AWS state in S3 | Accepted | 2026-08-25 |
| [0019]({{< relref "/docs/decisions/0019-cross-cloud-dns-federation.md" >}}) | Cross-cloud DNS federation — GKE workloads assume an AWS role for Route53 | Accepted | 2026-08-25 |
| [0020]({{< relref "/docs/decisions/0020-harbor-gcs-workload-identity.md" >}}) | Harbor on GCS — native driver with Workload Identity, not S3-compatible HMAC | Accepted | 2026-08-26 |
| [0021 ↗](https://airef.ogenki.io/docs/decisions/0021-gcs-fuse-for-model-weights-on-gcp/) | Cloud Storage FUSE for LLM model weights on GCP | Accepted | 2026-08-26 |
| [0022]({{< relref "/docs/decisions/0022-single-identity-provider-across-clouds.md" >}}) | One identity provider across both clouds, hosted on AWS and named by a variable | Superseded by [0024]({{< relref "/docs/decisions/0024-identity-provider-per-cloud.md" >}}) | 2026-08-27 |
| [0023]({{< relref "/docs/decisions/0023-portable-secret-store-names.md" >}}) | Secret store keys use a name grammar both clouds accept | Accepted | 2026-08-27 |
| [0024]({{< relref "/docs/decisions/0024-identity-provider-per-cloud.md" >}}) | The identity provider is deployable on either cloud, defaulting to AWS | Accepted | 2026-08-27 |
| [0025]({{< relref "/docs/decisions/0025-cloud-managed-secret-stores.md" >}}) | Cloud-managed secret stores as the store of record, OpenBao scoped to the PKI | Accepted | 2026-08-27 |
| [0026]({{< relref "/docs/decisions/0026-headlamp-auth-proxy-on-gke.md" >}}) | Headlamp authenticates behind an auth proxy on GKE, not against the cluster | Superseded by [0032]({{< relref "/docs/decisions/0032-workforce-identity-federation-for-gke-rbac.md" >}}) | 2026-08-28 |
| [0027]({{< relref "/docs/decisions/0027-primary-cloud-provider.md" >}}) | One primary cloud hosts the cross-cloud singletons — AWS by default, GCP when it runs alone | Accepted | 2026-08-29 |
| [0028]({{< relref "/docs/decisions/0028-harbor-oidc-config-overwrite-json.md" >}}) | Harbor's OIDC config is set declaratively via CONFIG_OVERWRITE_JSON, not a post-install script | Accepted | 2026-08-29 |
| [0029]({{< relref "/docs/decisions/0029-runlore-over-grafana-oncall.md" >}}) | RunLore and Slack over Grafana OnCall | Accepted | 2026-08-30 |
| [0030]({{< relref "/docs/decisions/0030-vector-as-log-shipper.md" >}}) | Vector as the log shipper | Accepted | 2026-08-30 |
| [0031]({{< relref "/docs/decisions/0031-per-cluster-observability-panes.md" >}}) | Per-cluster observability panes; Slack and RunLore are the pager | Accepted | 2026-08-30 |
| [0032]({{< relref "/docs/decisions/0032-workforce-identity-federation-for-gke-rbac.md" >}}) | Workforce Identity Federation restores per-user Kubernetes RBAC on GKE | Accepted | 2026-09-02 |
| [0033]({{< relref "/docs/decisions/0033-openbao-store-of-record-lineage.md" >}}) | OpenBao is the store of record, durable as a snapshot lineage, active on the primary cloud with restore-based fallback | Accepted | 2026-09-02 |
| [0034]({{< relref "/docs/decisions/0034-openbao-oidc-via-zitadel-project-roles.md" >}}) | Human access to OpenBao is ZITADEL OIDC, authorised by project roles, with userpass kept as break-glass | Accepted | 2026-09-05 |
| [0035]({{< relref "/docs/decisions/0035-own-headlamp-plugin-for-the-app-view.md" >}}) | An in-house Headlamp plugin gives the App abstraction its own view | Accepted | 2026-09-09 |
| [0036]({{< relref "/docs/decisions/0036-per-app-secret-ownership-via-zitadel-groups.md" >}}) | An app's secrets are owned by its own ZITADEL group, and the policy for each app is generated rather than templated | Accepted | 2026-09-10 |
| [0037]({{< relref "/docs/decisions/0037-alertmanager-native-slack-templates.md" >}}) | Slack notifications are rendered by Alertmanager's own templates, not by a Block Kit bridge | Accepted | 2026-09-12 |
| [0038]({{< relref "/docs/decisions/0038-agent-instructions-in-agents-md.md" >}}) | Agent instructions and skills are authored once in the open formats, with the Claude-specific paths as symlinks | Accepted | 2026-09-17 |
| [0039]({{< relref "/docs/decisions/0039-go-task-as-the-entry-point.md" >}}) | go-task is the entry point to the scripts, locally and in CI, and no script depends on it | Accepted | 2026-09-17 |
| [0040]({{< relref "/docs/decisions/0040-vendor-kubernetes-event-exporter-manifests.md" >}}) | Vendor kubernetes-event-exporter as plain manifests instead of a Helm chart | Accepted | 2026-09-21 |
| [0041 ↗](https://maku.build/docs/decisions/0041-agent-sandbox-gvisor-al2023/) | Coding agents run in agent-sandbox Sandboxes under gVisor, on a dedicated spot pool per cloud, with OpenHands as the harness profile | Accepted; partly superseded: each run is now its own gVisor pod | 2026-09-26 |
| [0042 ↗](https://maku.build/docs/decisions/0042-agent-router-identity-gateway/) | Agent Router is the agents' identity gateway, with role and data class encoded in the token audience and an in-pod proxy holding the tokens | Partly superseded by [0053](https://maku.build/docs/decisions/0053-agent-router-on-agentgateway/); runs now call the model gateway with their own token | 2026-09-26 |
| [0043 ↗](https://maku.build/docs/decisions/0043-octo-sts-for-agent-github-tokens/) | Agents get GitHub tokens from a self-hosted octo-sts, scoped per repository and role, and two rulesets confine their App to agent branches and no tags | Partly superseded: the factory mints run tokens; the two rulesets stand | 2026-09-26 |
| [0044 ↗](https://maku.build/docs/decisions/0044-room-session-protocol/) | Rooms are an AHP-shaped log we own, stored in CNPG, fanned out with Postgres LISTEN/NOTIFY | Accepted | 2026-09-27 |
| [0045 ↗](https://maku.build/docs/decisions/0045-merge-policy-gate/) | palantir/policy-bot, required through a repository ruleset, decides which agent PRs merge | Accepted; policy-bot now feeds Maku's merge gate, and the required check is `maku/merge-gate` | 2026-09-27 |
| [0046 ↗](https://airef.ogenki.io/docs/decisions/0046-frontier-providers-zai-and-bedrock/) | Frontier models through Z.ai and keyless Anthropic per cloud (Bedrock on aws-0, Vertex on gcp-0) | Partly superseded by [0054](https://airef.ogenki.io/docs/decisions/0054-agent-model-providers-anthropic-direct/): internal-data provider only | 2026-09-25 |
| 0047 | Reserved, not yet written: how a request's complexity is classified for routing (SP4) | Reserved | — |
| [0048 ↗](https://maku.build/docs/decisions/0048-agent-factory-orchestrator/) | A custom Task controller with Kueue admission orchestrates the agent factory | Accepted; partly superseded: a ResourceQuota replaces Kueue admission | 2026-09-27 |
| [0049 ↗](https://maku.build/docs/decisions/0049-room-client-and-human-auth/) | Humans reach rooms through a web UI the broker serves, behind oauth2-proxy | Accepted | 2026-09-27 |
| [0050 ↗](https://airef.ogenki.io/docs/decisions/0050-token-budgets-envoy-gateway-rate-limit/) | Token budgets on Envoy Gateway's global rate limit, costed from response metadata | Partly superseded by [0053](https://maku.build/docs/decisions/0053-agent-router-on-agentgateway/): Option 1, agent router only | 2026-09-25 |
| [0051 ↗](https://maku.build/docs/decisions/0051-otel-collector-agent-trace-gate/) | An OpenTelemetry Collector is the agent trace gate | Accepted | 2026-09-27 |
| [0053 ↗](https://maku.build/docs/decisions/0053-agent-router-on-agentgateway/) | The agent router runs on agentgateway; ai-gateway stays on Envoy Gateway | Accepted; partly superseded: runs call the model gateway, also on agentgateway | 2026-10-01 |
| [0054 ↗](https://airef.ogenki.io/docs/decisions/0054-agent-model-providers-anthropic-direct/) | Internal agent work calls the Anthropic API directly; public work stays on Z.ai, with OpenRouter optional | Accepted | 2026-10-01 |
| [0056 ↗](https://maku.build/docs/decisions/0056-local-first-factory-ux/) | The factory is driven from the developer's local agent, and a room is as visible as its repo | Accepted; partly superseded by [0059](https://maku.build/docs/decisions/0059-factory-from-your-coding-agent/) | 2026-10-08 |
| [0057 ↗](https://airef.ogenki.io/docs/decisions/0057-ai-platform-own-repository/) | The AI platform moves to its own repository, consumed by cloud-native-ref as a pinned artifact | Accepted | 2026-10-12 |
| [0063]({{< relref "/docs/decisions/0063-aws-to-gcp-workload-identity-federation.md" >}}) | aws-0 reaches Vertex AI through Workload Identity Federation on an AWS role | Accepted | 2026-11-26 |
| [0068]({{< relref "/docs/decisions/0068-runlore-ledger-backup-sidecar.md" >}}) | RunLore's ledger is backed up by a sidecar in its own pod | Accepted | 2026-12-26 |

Starting a new one? Copy the [template]({{< relref "/docs/decisions/template.md" >}}).
