---
title: AI Platform
weight: 50
description: "Model serving and Maku, the agent platform, published on their own site: airef.ogenki.io. This platform hosts them as an opt-in layer pulled from one signed artifact."
---

Two halves, one platform. **Serving** runs open-weights models on the cluster's own GPUs behind an
OpenAI-compatible gateway. **Agents** put models to work through [Maku](https://maku.build): a
labelled issue becomes a sandboxed agent run that opens a pull request, under its own identity, and
this repository is one of the repositories Maku works on.

{{< callout type="info" >}}
**The AI platform has its own repository and site.** Its manifests, ADRs, runbooks and docs live in
[`Smana/ai-native-ref`](https://github.com/Smana/ai-native-ref) and publish on
[airef.ogenki.io](https://airef.ogenki.io/docs/get-started/). Maku itself, the product, is documented
on [maku.build](https://maku.build). This platform pulls the AI layer as one signed, version-pinned
Flux artifact ([ADR-0057](https://airef.ogenki.io/docs/decisions/0057-ai-platform-own-repository/)).
{{< /callout >}}

## Three umbrellas

| Umbrella | Runs | Needs |
|---|---|---|
| `ai-gateway` | Envoy Gateway, Envoy AI Gateway, the LLM gateway and the semantic router: the OpenAI-compatible front door. The other two depend on it | CPU only |
| `agent-platform` | Maku: its factory, room broker, agent sandbox and runtime, agent router and MCP gateway, model gateway, Slack app, merge-gate resources, alerts and dashboards; plus the values that wire [RunLore]({{< relref "/docs/platform/observability/sre-agent.md" >}}) to Maku | CPU only: agents call frontier models through the gateways, never `llm-platform` |
| `llm-platform` | vLLM on GPU nodes, declared through Crossplane `InferenceService` claims and scaled by KEDA | GPUs |

## How it reaches a cluster

The host owns four things: the pin, the source, one umbrella `Kustomization` per layer, and the
contract the children may rely on. Everything under an umbrella comes from the artifact.

```mermaid
flowchart LR
  rel["ai-native-ref release<br/>signed OCI artifact"] --> pin["flux/sources/ocirepo-ai-native-ref.yaml<br/>tag + digest, cosign keyless"]
  pin -->|"ships suspended"| src["OCIRepository ai-native-ref"]
  patch["clusters/gcp-0/flux/flux-sources.yaml<br/>patch: suspend=false"] --> src
  src --> gw["ai-gateway"]
  gw --> ap["agent-platform"]
  gw --> lp["llm-platform<br/>(suspended)"]
  ap --> kids["children: ./clusters/gcp-0-agent-platform<br/>from the artifact"]
  vars["gke-gcp-0-vars ConfigMap"] -.->|"postBuild substitution"| kids
```

| Piece | Where | Rule |
|---|---|---|
| Pin | `flux/sources/ocirepo-ai-native-ref.yaml` | Tag **and** digest; Flux verifies the cosign keyless signature from ai-native-ref's release workflow |
| Source switch | `clusters/<cluster>/flux/flux-sources.yaml` | The source ships `suspend: true`; a cluster that runs any umbrella un-suspends it with a patch, in Git, so a rebuild comes up the same |
| Umbrellas | `clusters/<cluster>/{ai-gateway,agent-platform,llm-platform}.yaml` | `spec.path` points at `./clusters/<cluster>-<umbrella>` inside the artifact; `ai-gateway` goes first |
| Boundary | `scripts/ci/flux-schema/ai-boundary.yaml` | Which paths belong to the artifact, which host Kustomizations a child may `dependsOn`, which substitution keys it may read |
| Contract | [Host contract](https://airef.ogenki.io/docs/reference/host-contract/) | What this platform guarantees the AI layer: Flux names, substitution variables, Gateways, namespaces, OpenBao mounts, cloud roles |

CI renders exactly what a cluster applies: `task ai:overlay` verifies the pinned artifact and lays
it over the gitignored AI paths before the manifest, schema and policy gates run.

## What runs where

`gcp-0` is the live cluster. `aws-0` is torn down; its column is its Git state, which is what a
rebuild would apply.

| Umbrella | `gcp-0` (live) | `aws-0` (torn down; Git state) |
|---|---|---|
| `OCIRepository` `ai-native-ref` | un-suspended | un-suspended |
| `ai-gateway` | on | on |
| `agent-platform` (Maku) | on, and owns this repository | on, fenced out |
| `llm-platform` (GPU serving) | suspended | suspended |

**Only one factory acts on this repository.** The ownership fence `.github/agent-factory.yaml`
names it (`factory: gcp-0`); a Maku factory on any other cluster reads the fence and leaves the
repository alone. The same file binds the merge policies Maku applies to its pull requests here:
`docs-links` live, `docs` disabled, and `alert-rules`, `dead-links`, `deps-patch` and `deps-minor`
in shadow mode, where Maku evaluates the gate and records its verdict while a human merges.

### Host pieces outside the artifact

A few things the AI layer needs are cloud resources, so they live in this repository's OpenTofu and
reach the children as substitution variables:

| Need | gcp-0 | aws-0 |
|---|---|---|
| Gemini on Vertex AI for the model gateway | Workload Identity, with the prediction-only custom role `xplane_vertex_predict` | Workload Identity Federation from the gateway's AWS role, gated by `vertex_federation_enabled` ([ADR-0063]({{< relref "/docs/decisions/0063-aws-to-gcp-workload-identity-federation.md" >}})) |
| Maku `Repository` health | kube-state-metrics exports its conditions, which Maku's alerts read ([Metrics]({{< relref "/docs/platform/observability/metrics.md" >}})) | same |

See [Cloud support]({{< relref "/docs/platform/foundations/cloud-support.md#vertex-ai-for-the-agent-platform" >}})
for the variables.

## Turning it on for a cluster

{{% steps %}}

### Un-suspend the source

Add the patch to `clusters/<cluster>/flux/flux-sources.yaml`, as both clusters do.

### Resume the umbrellas, `ai-gateway` first

Set `spec.suspend: false` in `clusters/<cluster>/ai-gateway.yaml`, then in `agent-platform.yaml`.
`llm-platform.yaml` only on a cluster with a GPU budget.

### Point the fence at it

Only if this cluster's Maku should work on this repository: `factory: <cluster>` in
`.github/agent-factory.yaml`.

{{% /steps %}}

A `flux resume` alone lasts only until the next sync sets Git's value back. The full procedure,
including the secrets and the OIDC clients Maku needs, is on airef.ogenki.io.

{{< cards >}}
  {{< card link="https://airef.ogenki.io/docs/maku-deployment/" title="Maku on this platform ↗" icon="external-link" subtitle="The pinned host seams, active policies and Day-2 procedures." >}}
  {{< card link="https://airef.ogenki.io/docs/serving/" title="Model serving ↗" icon="external-link" subtitle="vLLM, the AI gateway and coding clients." >}}
  {{< card link="https://maku.build" title="Maku ↗" icon="external-link" subtitle="The product: quickstart, user guide and status." >}}
  {{< card link="https://airef.ogenki.io/docs/decisions/" title="AI decisions ↗" icon="external-link" subtitle="The AI ADRs, numbers unchanged." >}}
  {{< card link="https://github.com/Smana/ai-native-ref" title="ai-native-ref ↗" icon="github" subtitle="Manifests, runbooks, specs and plans." >}}
{{< /cards >}}
