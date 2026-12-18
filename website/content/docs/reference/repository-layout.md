---
title: Repository Layout
weight: 10
description: What lives where — top-level directories, the base/overlay pattern, and how a change maps to a domain.
lastVerified: 2026-12-18
---

Every deployable domain in this repository follows the same shape:
`<domain>/base/<component>/` holds the cloud-neutral Kubernetes manifests,
`<domain>/<cluster>/` overlays them for one cluster, and a Flux `Kustomization`
under `clusters/<cluster>/` (or a sibling `clusters/<cluster>-*/` for an opt-in
umbrella) wires the overlay into the reconciliation graph.

There are **two clusters**: `gcp-0`, the live one, and `aws-0`, torn down with
its tree kept so it can be rebuilt. Both read the same `base/` directories, so a
component is written once and overlaid twice. Infrastructure
that predates Kubernetes — the VPC, the cluster itself, OpenBao — lives under
`opentofu/<cloud>/` instead, orchestrated by Terramate.

The rule that keeps this honest: **anything in `base/` must work on both
clouds.** A manifest only one cloud can use belongs in that cloud's overlay,
even when both clouds happen to want a file of the same name — see
`infrastructure/aws-0/gapi/platform-public-gateway.yaml`, and
`clustersecretstore.yaml`, which exists under both
`security/aws-0/openbao/` and `security/gcp-0/openbao/` because one names the
AWS Secrets Manager provider and the other GCP Secret Manager.

{{< repo-tree >}}

## The base / overlay pattern

Within `infrastructure/`, `security/`, `observability/` and `tooling/`, each
component gets its own directory under `base/` — typically a `HelmRelease` or
a handful of raw manifests plus a `kustomization.yaml`. The cluster's own
`kustomization.yaml` lists which of those base components are
actually included; a component present under `base/` but absent (or commented
out) from the overlay is not deployed. `tooling/base/gha-runners` is the
clearest example — present under `base/`, commented out in
`tooling/aws-0/kustomization.yaml`, so the self-hosted CI runners stay off
by default.

This is also why the two clusters run different amounts of platform: `gcp-0`'s
overlays simply include fewer base components today. Which ones, and why, is on
[Cloud support]({{< relref "/docs/platform/foundations/cloud-support.md" >}}).

A handful of components bypass the shared overlay and get their own top-level
Flux `Kustomization` directly under `clusters/<cluster>/<domain>/` instead —
on `aws-0`: `crossplane-controller`, `karpenter`, `grafana-operator`,
`victoria-metrics`, `victoria-traces` and `zitadel`; `gcp-0` adds
`gapi`/`gapi-public` and four `security-*` Kustomizations (OpenBao, its
snapshots, public certs, Tailscale) — usually because they need their own
`dependsOn` ordering rather than sharing the domain's overlay lifecycle.

## Two deployment models in one tree

- **OpenTofu / Terramate** (`opentofu/`) provisions everything that has to
  exist *before* a Kubernetes API server does: the VPC, the cluster itself, and
  the OpenBao cluster. Split `opentofu/aws/`, `opentofu/gcp/` and
  `opentofu/shared/` — the last holding the tailnet and the AWS↔GCP
  federation (Route 53 for `gcp-0`, Vertex AI for `aws-0`), which belong to
  neither cloud. See
  [Commands]({{< relref "/docs/reference/commands.md" >}}).
- **Flux / Kustomize** (everything else) reconciles the cluster once it
  exists. `clusters/aws-0/` and `clusters/gcp-0/` are the entry points each
  cluster's `FluxInstance` points at; from there the dependency chain runs
  Namespaces → CRDs → Crossplane → workload identities → Security →
  Infrastructure → Observability → Applications.

## Opt-in surfaces

Several parts of the tree are deliberately inert by default, each gated
independently of the base/overlay mechanism above:

- **`opentofu/aws/llm-platform/`** — a Terramate stack tagged `opt-in`; its
  scripts no-op unless `TM_LLM_PLATFORM_ENABLED=true`.
- **The AI umbrellas** — `clusters/<cluster>/{ai-gateway,agent-platform,llm-platform}.yaml`,
  three Flux `Kustomization`s over the `ai-native-ref` artifact. Their child
  directories (`clusters/<cluster>-ai-gateway/` and siblings) are not in this
  repository: `task ai:overlay` lays them over a checkout for CI, and
  `.gitignore` keeps them out. What runs where is on
  [AI Platform]({{< relref "/docs/platform/ai-platform/_index.md" >}}).

- **`opentofu/<lane>/**`** — the directory *is* the cloud selector. Stacks
  under `aws/` and `gcp/` run only when `TM_CLOUD` names their lane (it defaults
  to `aws`); anything under `shared/` is owned by neither cloud and always runs.
  So an AWS deploy from `opentofu/` never builds GCP as a side effect, and a GCP
  one never rebuilds `aws-0`.

GPU serving on `aws-0` needs both the Terramate gate and the `llm-platform` umbrella released; on
`gcp-0` the umbrella is the only gate — see
[`clusters/AGENTS.md`](https://github.com/Smana/cloud-native-ref/blob/main/clusters/AGENTS.md).
