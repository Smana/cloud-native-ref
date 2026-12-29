---
title: SRE agent
weight: 50
description: RunLore — an LLM agent that receives Alertmanager webhooks, investigates them read-only against the live cluster, and writes what it learns back to a knowledge-base repository.
lastVerified: 2026-12-26
---

The rest of this section is about producing signals. This page is about the
thing that consumes them: an alert firing at 03:00 normally reaches a human
who then starts from nothing — reading the alert, opening dashboards,
correlating a deploy, remembering whether this happened before.

**[RunLore](https://github.com/Smana/runlore)** does that first pass. It receives the Alertmanager webhook,
investigates against the live cluster, posts a finding to Slack, and — when
the investigation taught it something — opens a pull request against a
knowledge-base repository so the next occurrence starts from the answer
rather than from nothing. Where [Maku](https://maku.build) runs beside it, a
finding can also become a fix: RunLore hands it to Maku's factory and checks
afterwards that the alert stopped.

{{< callout type="warning" >}}
**It is read-only on the cluster.** `rbac.allowActions: false` and the
`actions` config block is omitted entirely, which means mode `off`. RunLore
has no patch rights on Flux resources and no ability to change cluster state.
Its own writes are pull requests and issues on its knowledge-base repository,
and the [ledger backup](#the-ledger-backup) in its own bucket;
a fix to this repository goes through Maku's gates and a pull request, never
through RunLore. It investigates and reports; a human or a reviewed pull request
still changes the cluster.
{{< /callout >}}

## What happens to an alert

```mermaid
flowchart LR
  rule["VMRule fires"] --> am["Alertmanager<br/>runlore receiver"]
  flux["Flux Ready=False"] --> rl
  am -->|"bearer token"| rl["RunLore"]
  rl --> recall{"Known incident?<br/>(KB recall)"}
  recall -->|"high confidence"| slack["Slack #alerts<br/>finding + 👍 👎 🔕"]
  recall -->|"no"| inv["Investigate<br/>k8s · Flux · metrics · logs · Hubble"]
  inv --> slack
  inv -->|"verdict ≠ no_action"| kb["PR to Smana/runlore-kb"]
  inv -.->|"agent-platform live"| maku["Maku factory<br/>POST /v1/tasks"]
  maku -.->|"merged fix, 30 min soak"| verify["Ask Alertmanager:<br/>still firing?"]
```

1. **A `VMRule` fires** and Alertmanager sends a copy of every non-blackholed
   alert to the `runlore` receiver (`continue: true`, so Slack still gets it).
   RunLore's own policy decides what it investigates: only `severity: critical`
   (`triggers.incidents.match`), with a 30-minute dedup window on the alert
   fingerprint. Flux `Ready=False` conditions are a second, independent source.
2. **The webhook is authenticated.** RunLore fails closed: with a model
   configured, the alert webhook *must* carry a bearer token, because alert
   labels and annotations flow into the model prompt and therefore bill it.
   The token comes from an External Secret and Alertmanager posts it via
   `authorization.credentials_file`.
3. **Recall runs first.** The knowledge base is searched for a matching past
   investigation. On a high-confidence match RunLore answers from it with a few
   small model calls instead of a full investigation (`instant_recall.enabled: true`).
4. **Otherwise it investigates**, correlating Kubernetes object state, the
   GitOps change history, metrics from VictoriaMetrics, logs from
   VictoriaLogs and dropped flows from Hubble Relay — multi-source root cause,
   not just "what does `kubectl get` say".
5. **It posts the finding to Slack** in `#alerts`, with three controls:
   👍/👎 feed the outcome ledger, and 🔕 silences re-investigation of that
   trigger for 1 h, 4 h or 24 h. A silence ends early on a critical, on a 👎,
   or when the incident resolves.
6. **It drafts a knowledge-base PR**, one per blamed resource and cause. Four
   cases open nothing, and the finding stays in Slack:
   - confidence under 0.75;
   - a `no_action` verdict, because pilot data showed most of those were closed
     as noise;
   - a cause already covered. If the record is an open draft, RunLore updates one
     comment on it;
   - a fault that healed by itself, until it comes back within 30 days.

A trigger answered conclusively less than 30 minutes ago is not re-investigated
(`recurrence_cooldown`). That deliberately defers to humans: an inconclusive
verdict always retries, and a standing 👎 on the previous answer re-arms
investigation immediately. When a Flux failure keeps coming back with the same
cause, the wait doubles each time, up to 12 hours. A critical alert always keeps
the 30 minutes.

**When something fails, RunLore says so.** A failed investigation gets four
tries over about 20 minutes. At the hourly limit, alerts wait up to an hour for a
free slot, critical ones first. If RunLore still gives up, `#alerts` gets one
short "Not investigated" message with the reason. A finding that Slack does not
accept is tried again for an hour. After a restart, RunLore asks Alertmanager
which alerts are firing and picks up those nobody has looked at.

## From finding to fix, with Maku

RunLore's base values know nothing about Maku. The `agent-platform` umbrella
ships a second, optional values ConfigMap (`runlore-factory-values`, from
[ai-native-ref](https://airef.ogenki.io/)) that the HelmRelease merges after
the base one. With it, RunLore becomes one of Maku's intakes:

| Step | What happens |
|---|---|
| Hand-off | Each finding goes to the factory's API (`POST /v1/tasks` on `:8082`) as RunLore's own principal, with a cost ceiling. The factory holds every gate (confidence, daily cap); RunLore sends them all |
| Progress | Maku's room broker posts signed webhooks back to RunLore's `/factory/webhook` |
| Verification | After a fix merges, RunLore soaks 30 minutes, asks Alertmanager whether the alert still fires, and reports the verdict to the factory |
| Curation | The incident is drafted into the knowledge base once verified |
| Shared memory | The agent router's `runlore-kb` MCP target reads the knowledge base at RunLore's `/mcp` (`kb_search`, `kb_get`), so Maku's runs can recall past incidents too |

Without the umbrella, the ConfigMap is absent, the values are skipped
(`optional: true`) and RunLore runs exactly as described above.

## The knowledge base

The catalog is a separate repository, [`Smana/runlore-kb`](https://github.com/Smana/runlore-kb),
git-synced into the pod every 5 minutes at `/var/lib/runlore/catalog` — as a
**writable** mirror, so the loop is closed in both directions: recall reads
it, curation pushes pull requests to it through a GitHub App.

Alongside it sits an **outcome ledger** (`outcomes.jsonl`), which is what
turns accumulation into something closer to learning. A recall that never
resolves is rejected by the decay gate rather than being recommended forever,
and a 👎 in Slack feeds the same ledger.

Recall confidence is gated by an LLM reranker on a calibrated 0–1 match score
rather than a raw BM25 magnitude — which is what removed the need to hand-tune
scoring thresholds per corpus on this cluster.

Curation keeps the repository tidy on its own: a `Knowledge queue` issue lists
what waits for review (linked from Slack), sweeps comment, label and close
drafts (`curate.sweeps.mode: apply`), and drafts nobody kept close after 30 days
(`stale_after: 720h`). Changes to entries already merged, such as a newly
affected resource, wait in one shared upkeep PR.

What you do with a draft decides what RunLore does next:

| You | RunLore |
|---|---|
| merge it | answers from it the next time the cause returns |
| close it with `needs-work` | may propose a better draft at once |
| close it without a label | stays quiet about that cause for 90 days |
| close it with `not-kb-worthy` | never proposes it again |

### The ledger backup

The ledger is copied to a bucket, so a cluster rebuild keeps RunLore's memory. Two containers in
RunLore's pod do it (`observability/base/runlore/scripts/ledger-backup.sh`,
[ADR-0068]({{< relref "/docs/decisions/0068-runlore-ledger-backup-sidecar.md" >}})):

```mermaid
flowchart LR
  B[(Ledger bucket)] -->|no ledger on the volume| R[init: ledger-restore]
  R --> V[(Volume)]
  M[runlore] --> V
  V --> S[sidecar: ledger-save]
  S -->|every 5 min, and on stop| B
```

| | aws-0 | gcp-0 |
|---|---|---|
| Bucket | `<region>-ogenki-runlore-ledger` | `<project>-ogenki-runlore-ledger` |
| Object | `<cluster>/outcomes.jsonl`, overwritten and versioned | one `<cluster>/outcomes-<time>.jsonl` per save; the newest is restored |
| RunLore may | list, read and write that object | create and read in that bucket |
| Old copies expire after | 30 days | 365 days |

- While the bucket's state is unknown, nothing is uploaded. `ledger-backup: ERROR` in the logs says so.
- After a failed restore, or a ledger lost on the volume, saving stays off until a pod restart restores
  the saved history. If the bucket turns out to hold no copy, as on a first cluster, saving starts by itself.
- Neither container stops RunLore from starting or running.

## The model and its cost

GLM 5.2, reached over Z.ai's OpenAI-compatible API (`provider: openai` plus a
`base_url` — any provider name other than `anthropic` or `gemini` falls back
to the OpenAI wire protocol). The key arrives as `GLM_API_KEY` from an
External Secret; no credential is ever inlined.

`model.pricing` carries the list prices per million tokens, so RunLore reports
`runlore_investigation_cost_usd`. The `runlore-spend` VMRule rolls it up into
`runlore:investigation_cost_usd:increase1d`, dollars a day, recalls included.

## How it is deployed

| | |
|---|---|
| Chart | `deploy/helm/runlore` from the `runlore` `GitRepository` |
| Source | `flux/sources/gitrepo-runlore.yaml`, pinned to tag `v0.24.0` |
| Image | `0.24.0` — signed, multi-arch, SBOM-attested |
| Workload | `StatefulSet`, `replicaCount: 1`: the outcome ledger and the factory soaks live on its volume, and a StatefulSet keeps its claim across restarts |
| Storage | one RWO 1Gi PVC, via `volumeClaimTemplates` — platform default class (`gp3` on aws-0, `standard-rwo` on gcp-0) |
| Identity | `aws-0`: EKS Pod Identity `xplane-runlore` bound to the `runlore` ServiceAccount. `gcp-0`: a `GCPWorkloadIdentity` claim (`observability/gcp-0/runlore/workloadidentity.yaml`) — a direct principal binding: viewer roles on the project, create and read on the ledger bucket |
| Per-cloud overlay | `observability/gcp-0/runlore/` patches only what differs: the cloud provider block, the network policy that reaches the GKE metadata server, and the identity |
| Kustomization | `observability` |
| Switch | On in Git on both clusters, so it runs on whichever is up. Turning it off is three lines that move together: the `runlore` entry in `observability/<cluster>/kustomization.yaml`, the Alertmanager route in `vm-common-helm-values-configmap.yaml`, and the two rule files in `vmrules/kustomization.yaml` (`RunloreAgentDown` is `absent()`-based and would fire forever) |

{{< callout type="warning" >}}
**The chart tag and the image tag must move together.** The chart is rendered
from the `GitRepository` ref, and RunLore parses its config with
`KnownFields(true)` — so a chart newer than the binary emits config keys the
binary rejects and `serve` fails closed on startup. That is not a partial
upgrade, it is an outage: a chart that introduced `curate.sweeps` against an
older binary crashlooped on `field sweeps not found in type config.Curate` for
as long as the drift lasted. Note also that the image tag carries **no leading `v`**
(`0.20.0`, not `v0.20.0`) — GoReleaser publishes it that way, and a `v` prefix
lands the StatefulSet in `ImagePullBackOff`.
{{< /callout >}}

The `GitRepository` lives under `flux/sources/` rather than beside the
component under `observability/`, for the reason described in
[Repository Structure]({{< relref "/docs/platform/gitops/repository-structure.md" >}}):
a source placed under an app-owned directory inherits that directory's
`sharding.fluxcd.io/key` label, and the default shard's controllers then
cannot see the `HelmChart` derived from it — surfacing as "source not found"
on some unrelated HelmRelease, far from the actual cause.

## Network posture

- **One public route, one path.** The `HTTPRoute` exposes **only**
  `POST /slack/interactions` on `runlore.<domain>`, so Slack can deliver
  button clicks; every request is HMAC-verified against the signing secret
  with a ±5 minute replay window. `/webhook/alertmanager`, `/metrics`,
  `/mcp` and `/actions/*` deliberately have no route and the gateway answers 404.
  A Slack app has a single interactivity Request URL: point it at the cluster in
  use, `https://runlore.<domain>/slack/interactions`, or its buttons do nothing.
- **Ingress names its callers.** Left empty, the chart emits no `from:` at all
  and every pod in the cluster could post to the webhook. It is scoped instead:

  | Caller | Why |
  |---|---|
  | `observability` namespace | vmagent scrapes `/metrics`; Alertmanager and VMAlert post the incident webhook |
  | `room-broker` in `agent-system` | Maku's signed webhooks |
  | the `agent-router` Gateway in `agent-gateway` | the `runlore-kb` MCP target |
  | Cilium's `ingress` entity | Slack's button clicks through the shared Envoy, allowed by `observability/base/runlore/ciliumnetworkpolicy-ingress.yaml` |

- **Egress beyond the chart's 443 and 6443.** Without these, tool calls hang
  until they time out and every investigation runs half-blind against its own
  deadline:

  | Destination | Port | Used for |
  |---|---|---|
  | VictoriaMetrics (`vmsingle`) | 8428 | `query_metrics` |
  | VictoriaLogs | 9428 | `query_logs` |
  | Hubble Relay (`kube-system`) | 4245, the pod port behind the Service's 80 (plaintext gRPC) | `network_drops` |
  | Maku's factory (`agent-system`) | 8082 | the hand-off and the verdict |
  | Alertmanager | 9093 | the alerts firing at start, and the post-merge check |

- **The cloud identity endpoint.** On EKS, the Pod Identity endpoint
  (`169.254.170.23:80`) is allowed as the `host` entity, which is required on
  Cilium — see [Policies]({{< relref "/docs/platform/security/policies.md" >}}).
  On GKE, Cilium does not classify the metadata server as `host`, so the gcp-0
  overlay sets `networkPolicy.gcpWorkloadIdentity: true` and the chart allows
  it by address instead.

## Its own observability

RunLore is scraped like anything else (`vmServiceScrape`, 30s, `/metrics`) and
carries a Grafana dashboard plus **12 `VMRule` alerts** on its own health:
`RunloreAgentDown`, `RunloreNoActiveLeader`, `RunloreMultipleLeaders`,
`RunloreInvestigationsDropped`, `RunloreInvestigationThrottlingSustained`,
`RunlorePipelineStalled`, `RunloreInvestigationErrors`,
`RunloreToolErrorRateHigh`, `RunloreModelErrorRateHigh`,
`RunloreModelLatencyHigh`, `RunloreSlowResolution` and
`RunloreInvestigationCostHigh` — the last of which is the one worth having:
an agent that investigates in a loop is a cost surface, not only a reliability
one. The alerts ship from the base
(`observability/base/victoria-metrics-k8s-stack/vmrules/runlore.yaml`) to
**both** clusters, so an agent going dark on either cluster pages someone. See
[Dashboards & Alerts]({{< relref "/docs/platform/observability/dashboards-and-alerts.md" >}}).

## Known gaps

- **Recall thresholds are corpus-dependent.** The reranker removed the need to
  tune BM25 scores by hand, but `outcome_prior` and `outcome_floor` are still
  set from observed `recall_score` / `recall_rejections` behaviour rather than
  derived.
- **No cloud-native flow logs.** Network evidence comes from Hubble only;
  VPC flow logs and GCP firewall logs are not wired, so a drop outside Cilium's
  view (a cloud firewall, a security group) is invisible to the agent.
