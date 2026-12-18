---
title: Validation
weight: 30
description: Why manifests are validated as Flux's rendered desired state, not as raw source files, and the two properties that make the gate real.
lastVerified: 2026-12-18
---

"Git is the source of truth" only holds if what merges to `main` is actually
what Flux is about to apply. `./scripts/ci/validate-manifests.sh` is what keeps
that claim honest: it renders every Kustomize overlay and every `HelmRelease`
the same way Flux does, then gates the *rendered* result — not the source
tree — before a PR can merge. See [CI Workflows]({{< relref "/docs/reference/ci-workflows.md" >}})
for the full pipeline this runs in and [Commands]({{< relref "/docs/reference/commands.md" >}})
for how to run it locally.

It runs as `Kubernetes validation ☸`, one of the required checks on `main` —
the manifest gate in this pipeline:

![The CI pipeline: a pull request fans into ci.yaml's jobs, of which Kubernetes validation is the manifest gate, plus path-filtered workflows; the required checks gate the merge, after which Flux reconciles the cluster from main](/images/diagrams/ci-pipeline.svg)

```mermaid
flowchart LR
  overlay["ai-overlay.sh<br/>lay the pinned AI artifact over the tree"] --> subst["check-substitution.py<br/>+ check-ai-boundary.py"]
  subst --> vmrules["validate-vmrules.sh"]
  vmrules --> catalog["gen-catalog.sh<br/>→ .schemas/"]
  catalog --> render["render-bundle.py<br/>→ .bundle/"]
  render --> g1["flux schema validate"]
  render --> g2["polaris audit"]
  render --> g3["assert-cloud-shape.py"]
  render --> g4["assert-zitadel-floor.py"]
  render --> g5["Alertmanager templates"]
```

## Why render before validating

A raw `HelmRelease` or a Kustomize patch fragment is not a complete
Kubernetes object — it's an input to one. Validating the source tree checks
almost nothing, because almost nothing in the source tree is a finished
manifest. Rendering first, then validating, is what makes the gate check the
thing that actually reaches the cluster:

1. **`check-substitution.py`** — verifies every Flux Kustomization's variable
   wiring first, because it is the one check the rendered bundle cannot make:
   a missing `postBuild` lands literal `${var}` text on the cluster, and a
   `${var}` the cluster's own ConfigMap does not define substitutes to an
   empty string — both render schema-valid. **`check-ai-boundary.py`** runs
   beside it and fails on any reference across the host/AI boundary that the
   host contract does not list.
2. **`validate-vmrules.sh`** — checks the PromQL in every VMRule this
   repository authors.
3. **`gen-catalog.sh` → `.schemas/`** — builds the JSON Schema catalog for
   every kind the hosted ecosystem catalog lacks or carries stale (table
   below). Generated on every run and never committed, so it cannot drift from
   what it describes.
4. **`render-bundle.py` → `.bundle/`** — every top-level Kustomize overlay
   through `kustomize build` with Flux's `postBuild` substitutions applied,
   every `HelmRelease` through `helm template` with its own `spec.values`
   and `postRenderers`, standalone manifests copied verbatim.
5. **Five gates on `.bundle/`**: `flux schema validate` (structure and
   `x-kubernetes-validations` CEL rules), `polaris audit` (workload
   best practices — privilege escalation, capabilities, resource limits,
   image tags), `assert-cloud-shape.py` (gcp-0's agent and AI-gateway renders are
   GKE-shaped: the render fixtures once gave both clusters AWS values, so a
   GCP-only break rendered clean), `assert-zitadel-floor.py`, then the
   Alertmanager Slack template render. The AI platform's own invariants run in
   `ai-native-ref`; here its pinned artifact is overlaid first
   (`scripts/ci/ai-overlay.sh`), so the render still covers the whole cluster.

### Where each schema comes from

| Kinds | Source | Why not the hosted catalog |
|---|---|---|
| `cloud.ogenki.io/*` — `App`, `SQLInstance`, `EPI`, … | This repository's Crossplane XRDs | No public schema exists |
| `aigateway.envoyproxy.io/*`, `agentgateway.dev/*` | Rendered from the chart version the AI artifact pins | Absent, or tracking upstream rather than the pin |
| `karpenter.sh/*`, `karpenter.k8s.aws/*` | Rendered from the same OCI chart Flux installs | Present but stale: it predates fields in use |
| `agents.x-k8s.io/*` (agent-sandbox) | Rendered from its Git repository | No chart is published |
| `cloud.google.com/v1` `ComputeClass` | Vendored: `scripts/ci/flux-schema/vendored-crds/gke-computeclass.yaml` | GKE installs it itself and publishes no chart |
| `maku.ogenki.io/v1alpha1` `Factory`, `Repository`, `MergePolicy`, `Routine` | Vendored from a Maku release: `scripts/ci/flux-schema/vendored-crds/maku-*.yaml` | The manifests that use them live in the AI artifact; the CRDs ship with Maku |

A vendored CRD is refreshed by hand when the release it came from changes a
field this repository's manifests set. Forgetting to is loud, not silent: with
`skipMissingSchemas: false` an unknown field or kind fails the build.

## The two properties that make this gate real

**`skipMissingSchemas: false`.** Verified directly in `.fluxschema.yml`:

```yaml
validate:
  schemaLocation: [ ./.schemas, ..., default, ecosystem ]
  skipMissingSchemas: false
```

An unknown Kind **fails the build** instead of being silently skipped. The
setup this replaced ran kubeconform with `-ignore-missing-schemas`, so any
`cloud.ogenki.io` claim — `App`, `SQLInstance`, `EPI`, every Crossplane
composition this platform ships — went unvalidated for the life of the
repository, and the CI run still reported green. `Skipped: 0` is part of
what a passing run means here, not incidental detail.

**Polaris audits the rendered bundle, not the source tree.** Counting both
sides directly: the tree has **one** raw `Deployment` manifest
(`tooling/gcp-0/headlamp/token-exchange.yaml`); the rendered bundle has
**160 controllers** — 110 `Deployment`, 25 `Job`, 10 `StatefulSet`, 8
`DaemonSet`, 7 `CronJob` — everything else arrives as a `HelmRelease` and
only becomes a controller after `helm template` runs. A best-practices audit
pointed at the source tree would check one workload; pointed at the
rendered bundle, it checks what's actually scheduled.

## Requirements

`flux` ≥ 2.9 with the schema plugin (`mise install && flux plugin install schema`)
and Polaris at the `mise.toml` pin — `preflight.sh` hard-fails on a too-old client or a
missing plugin rather than silently falling back to whatever binary happens
to be first on `PATH`.
