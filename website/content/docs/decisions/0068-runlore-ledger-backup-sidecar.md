---
title: RunLore's ledger is backed up by a sidecar in its own pod
linkTitle: 0068 · RunLore ledger backup
weight: 680
description: An init container restores RunLore's outcome ledger and a native sidecar saves it to a bucket, so a cluster rebuild keeps its memory. Chosen over a CronJob and over building it into RunLore.
lastVerified: 2026-12-26
---

**Status**: Accepted
**Date**: 2026-12-26
**Deciders**: Platform Team
**Related Design**: `docs/superpowers/plans/2026-12-26-runlore-ledger-backup-plan.md` (not
published to this site, so this is a repo path rather than a link)

---

## Context

RunLore keeps past findings, votes and silences in one file, `outcomes.jsonl`, on the volume of
its pod. The volume goes away with the cluster, and these clusters are rebuilt routinely.

## Considered Options

| Option | Verdict |
|---|---|
| Init container and native sidecar in RunLore's pod, added by a Flux post-renderer | **Chosen** |
| CronJob | Rejected: the volume is `ReadWriteOnce`, and it would need its own identity, network policy and node affinity |
| Backup built into RunLore | Rejected: long-lived clusters do not need it |

## Decision

`ledger-restore` fills an empty volume from a bucket before RunLore starts. `ledger-save` copies
the file back every 5 minutes and once more after RunLore stops. While the bucket's state is
unknown, nothing is uploaded.

## Consequences

- **Positive**: RunLore gets no new code, and the backup uses the pod's existing identity and
  network access.
- **Negative**: RunLore's pod may now write to the cloud: one object on AWS, new objects in one
  bucket on GCP, no delete on either. A post-renderer patch we own depends on the chart's
  StatefulSet. Up to 5 minutes of the ledger can be lost if the node dies.
