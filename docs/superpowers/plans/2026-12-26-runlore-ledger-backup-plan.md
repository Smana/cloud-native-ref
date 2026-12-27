# RunLore ledger backup: design and plan

**Goal:** RunLore keeps its memory when a cluster is rebuilt.

Past findings, votes and silences live in `/var/lib/runlore/catalog/outcomes.jsonl`, on the volume
of `runlore-0`, which goes away with the cluster. The platform backs the file up and RunLore gets no
new code (RunLore spec "KB backlog upkeep", Q14). Why a sidecar:
[ADR-0068](../../../website/content/docs/decisions/0068-runlore-ledger-backup-sidecar.md).

```mermaid
flowchart LR
  B[(Bucket)] -->|empty or unrestored volume| R[init: ledger-restore]
  R --> V[(Volume)]
  M[runlore] --> V
  V --> S[sidecar: ledger-save]
  S -->|every 5 min, and after runlore stops| B
```

Script: [`ledger-backup.sh`](../../../observability/base/runlore/scripts/ledger-backup.sh).

## Rules

| Rule | Why |
|---|---|
| Saving starts only after a restore, a listing that says there is no copy, or with a ledger already on the volume | An unknown state must never replace the good copy |
| A failed restore leaves a marker, `outcomes.jsonl.unrestored`. While it is there, the next start restores again and puts the saved lines before the local ones | Otherwise the short ledger passes for a good one one restart later |
| The sidecar never writes to the ledger. If it disappears or no longer starts like the last copy (a compaction `checkpoint` aside), the sidecar leaves the marker and stops saving | RunLore removes its whole catalog directory when a first git clone fails; a second writer on a live file can lose a line |
| If a copy becomes readable after a failed restore, the sidecar says to restart the pod | On gcp-0 the grant and RunLore are applied together |
| If the bucket becomes readable after a failed restore and holds no copy, saving turns on | On a first cluster the bucket is created next to RunLore, so the restore can run before it exists |
| Neither container blocks RunLore: the restore is bounded to 60 s and exits 0, the sidecar never exits, and neither has a probe | A failing container would keep alerts from RunLore |
| No delete permission | RunLore's pod must not be able to destroy the backup |

## Storage

| | aws-0 | gcp-0 |
|---|---|---|
| Bucket | `${region}-ogenki-runlore-ledger` | `${project_id}-ogenki-runlore-ledger` |
| Save | overwrites `<cluster>/outcomes.jsonl`, versioned | a new `<cluster>/outcomes-<time>.jsonl`: overwriting in GCS needs `storage.objects.delete` |
| Restore | that object | the newest live one |
| Expiry | old versions after 30 days | noncurrent after 30 days, any object after **365**: 30 could delete the only copy during a long teardown |

On aws-0, `eks-pod-identities` health-checks `xplane-runlore`, so the pod is created after its Pod
Identity association: the variables are injected only at pod creation.

## Left out

`factory.jsonl`, and an alert on `ledger-backup: ERROR`.

## Prove it on a real cluster

- [ ] After a deploy, the object appears within 5 minutes.
- [ ] Delete the pod: the last save is newer than RunLore's last ledger line.
- [ ] Rebuild the cluster: the log says `restored N lines`, and an alert seen before shows its past occurrences.
- [ ] Remove the permission for a moment: RunLore still starts, the log says that saving is off, and the object is unchanged.
