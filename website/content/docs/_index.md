---
title: Documentation
weight: 1
description: Everything about building, running and reusing this platform.
lastVerified: 2026-12-18
---

This platform runs on **AWS EKS and GCP GKE**, from one repository and one Flux
tree, and is reconciled entirely by Flux. Where you go next depends on what you
want from it.

New here and wondering which cloud does what?
[Cloud support]({{< relref "/docs/platform/foundations/cloud-support.md" >}}) is
the side-by-side: matching managed services, the decisions that made the lanes
differ, and what is still missing on GCP.

- **[Get Started]({{< relref "/docs/get-started/_index.md" >}})** — deploy it into
  your own account. Prerequisites, three stages, first application, teardown.
- **[Platform]({{< relref "/docs/platform/_index.md" >}})** — one section per
  domain: what runs, why it was chosen, and how it is wired.
- **[Concepts]({{< relref "/docs/concepts/_index.md" >}})** — the ideas being
  demonstrated, rather than the configuration that demonstrates them.
- **[Guides]({{< relref "/docs/guides/_index.md" >}})** — task-oriented: reuse
  this repository, add an application, add a cloud provider, debug a failure.
- **[Reference]({{< relref "/docs/reference/_index.md" >}})** — repository layout,
  technology stack, commands, CI, the platform constitution.
- **[Decisions]({{< relref "/docs/decisions/_index.md" >}})** — the architecture
  decision records, including what each choice was made *over*.
- **[AI platform ↗](https://airef.ogenki.io/)** — model serving, the AI gateway
  and [Maku](https://maku.build), an opt-in layer on this platform with its own
  repository and site.
