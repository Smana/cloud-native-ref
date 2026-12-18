---
title: Logs
weight: 20
description: VictoriaLogs and Vector, kubernetes-event-exporter, loggen, and the LogsQL syntax rules that are easy to get wrong.
lastVerified: 2026-12-18
---

## VictoriaLogs

`observability/base/victoria-logs/` follows the same single/cluster split as
the metrics stack: `helmrelease-vlsingle.yaml` (chart `victoria-logs-single`)
is active; `helmrelease-vlcluster.yaml` (chart `victoria-logs-cluster`: 3
replicas, HPA 2→10 on `vlselect`/`vlinsert`) is present but
commented out of `kustomization.yaml`. Retention is explicit on both variants:
`retentionPeriod: 7d`, capped by `retentionDiskSpaceUsage` (`8GiB` on the
active vlsingle, whose PVC is 10Gi; `9GiB` on the standby vlcluster). Always
write the unit suffix: a unit-less `retentionPeriod` means **months** in the
VictoriaMetrics chart family.

**The log shipper is Vector**, not Fluent Bit or Promtail —
[ADR-0030]({{< relref "/docs/decisions/0030-vector-as-log-shipper.md" >}})
records the choice.

```mermaid
flowchart LR
  pods["Container stdout<br/>every node"] --> vector["Vector<br/>DaemonSet"]
  events["Kubernetes Events"] --> kee["kubernetes-event-exporter"]
  vector -->|"jsonline, VL-* headers"| vl[("VictoriaLogs<br/>vlsingle :9428")]
  vector -->|"PostgreSQL plans"| vl
  kee -->|"Loki push API"| vl
  vl --> grafana["Grafana<br/>VictoriaLogs datasource"]
  vl --> vmalert["VMAlert victoria-logs<br/>rules labelled vmlog: true"]
  vmalert -->|"recording rules"| vm[("vmsingle :8428")]
  vmalert --> am["Alertmanager"]
```

### One Vector pipeline, shared between both variants

The Vector pipeline — sources, transforms, the PostgreSQL plan-history sinks
and their unit tests — lives in the `vl-common-helm-values` ConfigMap
(`observability/base/victoria-logs/vl-common-helm-values-configmap.yaml`) and
is applied to **both** HelmReleases via `valuesFrom`. Sharing it is what keeps
a scale-out honest: a cluster variant with its own copy, or none, would drop
the whole PostgreSQL plan-history pipeline without any diff saying so.

Three things deliberately stay inline per variant:

- **`securityContext` blocks** — the manifest-validation renderer resolves
  `spec.values` only, so Polaris-audited fields must not move into a
  ConfigMap.
- **Retention** — the two charts spell it under different keys
  (`server.*` vs `vlstorage.*`).
- **The general catch-all sink** — it is chart-specific. The single chart's
  generated sink is named `vlogs-0` and is overridden inline in
  `helmrelease-vlsingle.yaml` (to add the `VL-*` headers); the cluster chart
  ships its own `vlogs` sink already pointed at `vlinsert`. A shared copy
  would double every general log line in cluster mode.

The shared PG sinks carry the vlsingle (active) URIs;
`helmrelease-vlcluster.yaml` overrides both to `vlinsert:9481` by
`spec.values` deep-merge.

## LogsQL syntax rules

These are correct and non-obvious enough that getting them wrong produces
queries that silently return nothing, not an error:

1. **Kubernetes labels use dot notation, not underscores.** `kubernetes.container_name`,
   `kubernetes.pod_namespace`, `kubernetes.pod_name` — never `kubernetes_container_name`.
   Confirmed directly in Vector's own sink config:
   ```yaml
   # observability/base/victoria-logs/helmrelease-vlsingle.yaml
   VL-Stream-Fields: stream,kubernetes.pod_name,kubernetes.container_name,kubernetes.pod_namespace
   ```
2. **After `| unpack_json`, fields are prefixed `log.`** — `log.level`,
   `log.trace_id`, not the bare field name. Confirmed by the trace-correlation
   derived field on the Grafana datasource, which matches the FIELD rather
   than the rendered line — `_msg` holds only the message text, so a regex
   over the line could never match it:
   ```yaml
   # observability/base/victoria-logs/grafana-datasource.yaml
   matcherType: "label"
   matcherRegex: "log.trace_id"
   ```
3. **Grafana dashboard JSON needs `$${var}` (double dollar), not `${var}`,**
   to survive Flux `postBuild` substitution — Flux collapses `$${` to `${`
   at render time, so a single `$` gets eaten before Grafana ever sees the
   variable. Confirmed in the same datasource file:
   ```yaml
   url: "$${__value.raw}"
   ```
   and in VictoriaTraces' datasource (`tracesToMetrics` queries use
   `sum(rate(http.server.request.duration_count{$$__tags}[5m]))` — dot-named,
   because the app emits OTel semconv metrics; `http_server_requests_total`
   never existed here).

**Worked example**, combining rules 1 and 2:

```logsql
{kubernetes.container_name="myapp"} | unpack_json | log.level:error | limit 10
{kubernetes.pod_namespace="apps"} | limit 10
```

## kubernetes-event-exporter

Watches Kubernetes Events cluster-wide (`clusterName: "${cluster_name}"` tag)
and pushes every event to the deployed vlsingle's Loki-compatible endpoint —
`victoria-logs-victoria-logs-single-server` on port 9428
(`observability/base/kubernetes-event-exporter/config.yaml`). That is the
**only** path events take: there is no `dump`-to-stdout receiver for Vector to
re-ingest, so if the exporter stops, events stop arriving — which is what its
alert is for. The exporter's own operational logs are structured
(`logFormat: json`, `logLevel: info`).

| | |
|---|---|
| Image | `ghcr.io/civitatis/kubernetes-event-exporter`, a maintained community fork |
| Manifests | Vendored as plain YAML under `observability/base/kubernetes-event-exporter/` — no chart ([ADR-0040]({{< relref "/docs/decisions/0040-vendor-kubernetes-event-exporter-manifests.md" >}})) |
| Metrics | A `ServiceMonitor` shipped beside the Deployment |
| Alert | `KubernetesEventExporterWatchErrors` (`severity: warning`, sustained `rate > 0` for 15m), a standalone `VMRule` in `vmrule.yaml` |

The alert's message deliberately names no namespace: the fork registers
`WatchErrors` as a labelless counter, so a per-namespace grouping could never
match anything.

## loggen

A synthetic log generator (`observability/base/loggen/`) — two replicas
producing JSON logs at roughly 10/s with a 10% synthetic error rate
(`--sleep 0.1 --error-rate 0.1 --format json --latency 0.2`). It exists to
exercise the log pipeline and dashboards with predictable traffic, not to
represent a real workload — which is why it is applied on `aws-0` only:
`observability/gcp-0/kustomization.yaml` deliberately skips it, since
nothing on `gcp-0` consumed its ~1.7M lines/day.

### Alerting on logs

`loggen` ships the one real, deployed example of a **LogsQL-flavored**
`VMRule` in this repo — `type: vlogs` instead of the implicit PromQL type,
demonstrating both syntax rules above in a single `expr`:

```yaml
# observability/base/loggen/demo-vmrule.yaml
apiVersion: operator.victoriametrics.com/v1beta1
kind: VMRule
metadata:
  name: loggen
  labels:
    vmlog: "true"
spec:
  groups:
    - name: loggen
      type: vlogs
      rules:
        - alert: LoggenHTTPError500
          expr: 'kubernetes.pod_labels.app.kubernetes.io/instance:"loggen" AND log.status:"5"* | stats by (kubernetes.pod_name) count() as server_errors | filter server_errors:>100'
```

It fires when one pod logs more than 100 responses with a 5xx status inside
the rule's window.

The `vmlog: "true"` label is what makes this rule visible to
`victoria-logs`'s own `VMAlert` (`vmalert-vlsingle.yaml`), whose
`ruleSelector.matchLabels` is scoped to exactly that label — VictoriaMetrics'
default `VMAlert` (evaluating PromQL rules against `vmsingle`) never sees it.
Three more settings on that `VMAlert` matter when you add rules:

| Setting | Value | Why |
|---|---|---|
| `ruleNamespaceSelector` | `{}` | Rules are selected from **every** namespace, not only `observability`. A LogsQL `VMRule` shipped by another repository — the AI platform's, for instance — is evaluated as long as it carries `vmlog: "true"` |
| `remoteWrite` / `remoteRead` | `vmsingle-victoria-metrics-k8s-stack` on `:8428` | Recording rules and alert state land in, and restore from, the metrics store — VictoriaMetrics single serves both APIs on `:8428` |
| `remoteWrite.disablePathAppend` | `"true"` | The URL already carries `/api/v1/write`; without the flag VMAlert appends it a second time |
| `externalLabels.cluster` | `${cluster_name}` | Every log-based alert says which cluster it came from, as the PromQL ones do |

The vlcluster variant (`vmalert-vlcluster.yaml`) carries the same settings
against `vlselect`.
