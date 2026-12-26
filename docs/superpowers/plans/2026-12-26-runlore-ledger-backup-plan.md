# RunLore ledger backup: design and plan

**Goal:** RunLore keeps its memory when a cluster is rebuilt.

RunLore remembers past findings, votes, recall results and silences in one file, `/var/lib/runlore/catalog/outcomes.jsonl`, on the volume of `runlore-0`. The volume goes away with the cluster. Checked on aws-0 on 2026-12-26: the claim `catalog-runlore-0` is as old as the cluster.

Decided by the owner (RunLore spec "KB backlog upkeep", Q14): the platform backs the file up, and RunLore gets no new code.

## Design

```mermaid
flowchart LR
  B[(Bucket<br/>cluster_name/outcomes.jsonl)]
  subgraph pod[Pod runlore-0]
    R[init: ledger-restore] --> S[sidecar: ledger-save] --> M[runlore]
    V[(Volume)]
  end
  B -->|only when the volume has no ledger| R
  R --> V
  M --> V
  V -->|every 5 min, and after runlore stops| S
  S --> B
```

| Choice | Why |
|---|---|
| Both containers live in RunLore's pod | The volume is `ReadWriteOnce`. The pod already has a cloud identity and may already reach port 443. A CronJob would need its own identity, policy and node affinity |
| Added with a Flux post-renderer | The chart has no option for extra containers. `observability/base/loggen` already uses one |
| The save container is a native sidecar | Kubernetes stops it after RunLore, so the last save has everything |
| Image `ghcr.io/smana/openbao-snapshot:v0.3.1` | It already ships `aws` and `gcloud`, for both architectures |
| One object per cluster, in a versioned bucket | Two clusters never overwrite each other, and a bad save can be undone |

**The rule that protects the backup:** the sidecar saves only after a successful restore, or once the bucket has confirmed that it holds no file for this cluster. If the restore fails, RunLore starts with an empty memory, and nothing is saved until the next start. Otherwise the empty file would replace the good one.

**Neither container ever blocks RunLore.** The restore gives up after 60 seconds and exits 0. The sidecar logs its errors and never exits, because a crashing sidecar would make the pod unready and stop alerts from reaching RunLore.

## Global constraints

- Run as UID 65532, like RunLore: the file has mode 0600.
- `restricted` pod security: no root, no added capabilities, read-only root filesystem, `RuntimeDefault` seccomp.
- The bucket outlives the cluster: `managementPolicies` without `Delete`, as in `infrastructure/aws-0/cloudnative-pg/s3-bucket.yaml`.
- Requests and limits on both containers.

## Task 1: The script, with its test

**Files:** create `observability/base/runlore/scripts/ledger-backup.sh` and `scripts/ci/tests/test-runlore-ledger-backup.sh`.

- [ ] **Write the test first.** It puts a fake `aws` and `gcloud` on `PATH` that read and write a local folder.

| Case | Expected |
|---|---|
| Volume has a ledger | Nothing is downloaded, saving is allowed |
| No ledger, the bucket has one | Restored with mode 0600, saving is allowed |
| No ledger, the bucket has none | Nothing is created, saving is allowed |
| The download fails | Exit 0, no partial ledger, **saving is not allowed** |
| Save not allowed | No upload |
| Ledger unchanged since the last save | No upload |
| The upload fails | Logged, the loop goes on, and the next round tries again |
| TERM during the wait | One last save, then exit 0 |

- [ ] **Write the script.**

```sh
#!/bin/sh
# Keeps RunLore's outcome ledger in a bucket. Usage: ledger-backup.sh restore|save
set -u
LEDGER=${LEDGER:-/var/lib/runlore/catalog/outcomes.jsonl}
STATE=${STATE:-/state}                       # emptyDir shared by the two containers
OBJECT="$BUCKET_NAME/$CLUSTER_NAME/outcomes.jsonl"
log() { echo "ledger-backup: $*"; }

exists() { # 0 yes, 1 no, 2 unknown. Only a listing that worked can say "no".
  case "$CLOUD" in
    aws) out=$(aws s3api list-objects-v2 --bucket "$BUCKET_NAME" --prefix "$CLUSTER_NAME/outcomes.jsonl" \
           --query 'length(Contents || `[]`)' --output text) || return 2 ;;
    gcp) out=$(gcloud storage objects list "gs://$BUCKET_NAME/$CLUSTER_NAME/**" --format='value(name)') || return 2
         out=$(printf '%s' "$out" | grep -c 'outcomes.jsonl$') ;;
  esac
  [ "$out" != 0 ]
}
copy() {
  case "$CLOUD" in
    aws) aws s3 cp --only-show-errors "$1" "$2" ;;
    gcp) gcloud storage cp --quiet "$1" "$2" ;;
  esac
}
remote() { case "$CLOUD" in aws) echo "s3://$OBJECT" ;; gcp) echo "gs://$OBJECT" ;; esac; }

restore() {
  if [ -s "$LEDGER" ]; then log "ledger found on the volume"; touch "$STATE/may-save"; return 0; fi
  for try in 1 2 3; do
    exists; case $? in
      1) log "no saved ledger for $CLUSTER_NAME"; touch "$STATE/may-save"; return 0 ;;
      0) if copy "$(remote)" "$STATE/in" && cp "$STATE/in" "$LEDGER.restore" &&
            chmod 600 "$LEDGER.restore" && mv "$LEDGER.restore" "$LEDGER"; then
           log "restored $(wc -l <"$LEDGER") lines"; touch "$STATE/may-save"; return 0
         fi ;;
    esac
    sleep "${RETRY:-$((try * 5))}"
  done
  log "ERROR restore failed: starting without memory, saving is off until the next start"
}
save() {
  [ -f "$STATE/may-save" ] && [ -s "$LEDGER" ] || return 0
  cp "$LEDGER" "$STATE/out" || return 0      # a stable copy: RunLore keeps writing
  cmp -s "$STATE/out" "$STATE/last" && return 0
  if copy "$STATE/out" "$(remote)"; then mv "$STATE/out" "$STATE/last"; else log "ERROR save failed"; fi
}

case "$1" in
  restore) restore; exit 0 ;;
  save) trap 'save; exit 0' TERM INT
        while :; do save; sleep "${INTERVAL:-300}" & wait $!; done ;;
esac
```

A copy taken while RunLore writes can end in half a line. RunLore skips a line it cannot read, and the next save replaces the copy.

- [ ] Run the test, `shellcheck`, then commit.

## Task 2: The buckets

**Files:** create `observability/aws-0/runlore-ledger/` (Bucket, BucketVersioning, BucketPublicAccessBlock) and `observability/gcp-0/runlore/gcs-bucket.yaml`.

- [ ] Name them `${region}-ogenki-runlore-ledger` and `${project_id}-ogenki-runlore-ledger`. Crossplane may already create `${region}-ogenki-*` on AWS (`opentofu/aws/eks/init/iam.tf:185`).
- [ ] Turn versioning on, and expire old versions after 30 days.
- [ ] Check that both render, then commit.

## Task 3: The permissions

**Files:** modify `security/base/epis/runlore.yaml` and `observability/gcp-0/runlore/workloadidentity.yaml`.

- [ ] AWS: allow `s3:ListBucket` on the bucket, and `s3:GetObject` and `s3:PutObject` on `aws-0/outcomes.jsonl` only. Without `ListBucket`, a missing file answers 403 and looks like a failure.
- [ ] GCP: grant object read, write and list on this bucket only, not on the project.
- [ ] Update the comments that say RunLore's identity is read-only. **This is the first cloud write RunLore's pod may do**, so the PR must say it.

## Task 4: The containers

**Files:** modify `observability/base/runlore/{helmrelease.yaml,kustomization.yaml}` and `observability/gcp-0/runlore/helmrelease.yaml`.

- [ ] Ship the script with a `configMapGenerator`.
- [ ] Add a post-renderer patch on `StatefulSet/runlore`: init container `ledger-restore`, then init container `ledger-save` with `restartPolicy: Always`. Mount the `catalog` volume, a `state` emptyDir, the script and a `tmp` emptyDir (`HOME=/tmp`). Set `CLOUD`, `BUCKET_NAME` and `CLUSTER_NAME`.
- [ ] Wrap the restore command in `timeout 60`, followed by `|| true`, so that it can never block the pod.
- [ ] On gcp-0, patch `CLOUD` and `BUCKET_NAME`.
- [ ] Add a CI test, next to `test-runlore-factory-ca-mount.py`, that renders both overlays and checks the order of the containers, the UID and the mounts.

## Task 5: Prove it on a real cluster

- [ ] After a deploy, the object appears within 5 minutes.
- [ ] Delete the pod: the last save is newer than RunLore's last ledger line.
- [ ] Rebuild the cluster: the log says `restored N lines`, and an alert seen before shows its past occurrences.
- [ ] Remove the permission for a moment: RunLore still starts, the log says that saving is off, and the object is unchanged.

## For the owner to decide

1. **`factory.jsonl` sits next to the ledger.** Back it up too? Suggested: not in this change. It describes work in progress that may no longer exist after a rebuild.
2. **An alert when saving fails.** Suggested: a log-based rule on `ledger-backup: ERROR`, in a second PR.
