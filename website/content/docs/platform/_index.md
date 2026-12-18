---
title: Platform
weight: 20
description: Every domain the platform runs — networking, security, GitOps, observability, and the developer-facing abstraction on top.
lastVerified: 2026-12-18
---

One section per domain: what runs, why it was chosen over the alternatives,
and how it is wired together. Foundations and GitOps first, then networking
and security, then the developer platform and observability. The AI platform
— self-hosted model serving, the AI gateway and [Maku](https://maku.build),
the agent platform that turns labelled issues into pull requests — is an
opt-in layer published from its own repository.

{{< cards >}}
  {{< card link="/docs/platform/foundations/" title="Foundations" icon="cube" subtitle="OpenTofu, Terramate, and the three-stage model two clouds implement — gcp-0 on GKE Standard, aws-0 on EKS — before Flux takes over; Cloud support maps where they differ." >}}
  {{< card link="/docs/platform/gitops/" title="GitOps" icon="refresh" subtitle="Why Flux, the dependency hierarchy, Headlamp as the cluster UI, and how manifests are validated before they merge." >}}
  {{< card link="/docs/platform/networking/" title="Networking" icon="switch-horizontal" subtitle="Cilium as the eBPF data plane, Gateway API as the routing model, and Tailscale for every private service." >}}
  {{< card link="/docs/platform/security/" title="Security" icon="lock-closed" subtitle="OpenBao's PKI and secrets engine, ZITADEL sign-in, cert-manager and External Secrets, Kyverno and CiliumNetworkPolicy defaults." >}}
  {{< card link="/docs/platform/developer-platform/" title="Developer Platform" icon="cube-transparent" subtitle="The App claim, its data services, and the App Wizard — a Crossplane Configuration package pinned from a sibling repo." >}}
  {{< card link="/docs/platform/observability/" title="Observability" icon="chart-bar" subtitle="VictoriaMetrics, VictoriaLogs, and VictoriaTraces under one Grafana, plus the SRE agent that reacts to their alerts." >}}
  {{< card link="/docs/platform/ai-platform/" title="AI Platform" icon="sparkles" subtitle="How this platform hosts the AI layer: the signed ai-native-ref pin, its three Flux umbrellas, and what runs where." >}}
  {{< card link="https://maku.build" title="Maku ↗" icon="user-group" subtitle="Label an issue and a team of sandboxed agents opens, reviews and revises the pull request, while you watch the room and steer. Running on gcp-0." >}}
{{< /cards >}}
