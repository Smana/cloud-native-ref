---
title: Restore a database from object storage
weight: 40
description: How a CloudNativePG cluster bootstraps from a frozen backup, the check that will refuse it, and how to verify the restore actually worked.
lastVerified: 2026-12-18
---

A `SQLInstance` claim can bootstrap a brand-new database from a backup in object
storage instead of starting empty. `security/gcp-0/zitadel` does exactly that on
every rebuild of `gcp-0`, today from the `zitadel-20261127-609288c0` seed. This
page is the procedure, the check that refuses a bad restore, and how to verify a
good one.

```mermaid
flowchart LR
  live[("Live cluster<br/>xplane-NAME-cnpg-cluster-UID/")] -->|"1 · cnpg-promote-seed.sh<br/>backup, WAL switch, copy, verify"| seed["Frozen seed<br/>NAME-DATE-UID/"]
  seed -->|"objectStoreRecovery.path<br/>in the claim"| next[("Next generation<br/>new UID, empty archive")]
  next -->|"4 · verify"| ok["Data and logins back"]
```

## Why bother

A ZITADEL that bootstraps **empty** loses, on every rebuild, everything the
setup scripts cannot recreate:

- the Google IdP's **user links**, and
- **any human user at all** — which exists only after a first interactive login,
  and therefore cannot be seeded by a script that runs at bootstrap.

`scripts/provision/zitadel-oidc-clients.sh` and `scripts/provision/zitadel-idp.sh` can rebuild the
provider, the clients, the project, its roles and the login policy. They cannot
rebuild the fact that a person logged in once. Restoring is the difference
between *the platform comes back* and *the platform is rebuilt and everyone logs
in again to re-earn their grants*.

## 1. Freeze a seed

Recovery points at a **frozen, dated prefix**, never at the live cluster's own
archive — a live prefix keeps changing under you, and the whole point is a known
state you can return to.

```bash
./scripts/ops/k8s/cnpg-promote-seed.sh --cluster xplane-zitadel --namespace security \
  --cloud gcp --bucket <project>-ogenki-cnpg-backups --apply
```

It discovers the live prefix from the cluster's own `serverName` rather than
guessing it from the claim name, takes a one-shot Backup, forces the final WAL
segment out before copying — the step that, skipped in a hand copy, leaves a
seed that cannot be restored — and verifies the result actually holds a
restorable base backup rather than counting objects.

On AWS the same command takes `--cloud aws --bucket <region>-ogenki-cnpg-backups`.

{{< callout type="warning" >}}
**A ZITADEL seed restores only under the masterkey that wrote it.** The key is
`ZITADEL_MASTERKEY` in OpenBao `platform/zitadel/envvars`, outside the backup.
Confirm the writing directory's key is in that lineage before you rely on a
seed: a directory whose masterkey existed only in the cluster left an archive
nothing can restore.
{{< /callout >}}

Then point the claim at it — `security/gcp-0/zitadel/kustomization.yaml`:

```yaml
- op: replace
  path: /spec/objectStoreRecovery/path
  value: zitadel-20261127-609288c0
```

### On a rebuild, restore the newest generation

**Restore the directory's newest generation, never an older seed.** The admin PAT and the
OIDC client ids in the secret stores were written by the newest directory. An older seed
predates them, and every IdP and OIDC step of `gke/init` then fails with HTTP `401` and
`App.NotFound`: the stored PAT is newer than the directory it is presented to.

The cluster that wrote the newest generation is usually gone, so `cnpg-promote-seed.sh`
cannot freeze it. Find the newest generation by its last WAL, copy it server-side to a
dated name, and verify the copy:

```bash
B=gs://<project>-ogenki-cnpg-backups
gcloud storage ls "$B/"                                   # xplane-zitadel-cnpg-cluster-<uid>/ prefixes
gcloud storage ls -l "$B/xplane-zitadel-cnpg-cluster-*/wals/**" | sort -k2 | tail -1

gcloud storage cp --recursive "$B/xplane-zitadel-cnpg-cluster-b7ee8335/*" \
  "$B/zitadel-20261114-b7ee8335/"
./scripts/ops/k8s/cnpg-promote-seed.sh --verify-seed zitadel-20261114-b7ee8335 \
  --cloud gcp --bucket <project>-ogenki-cnpg-backups
```

Name the seed after the last WAL's date and the generation's uid. Freeze it soon after a
teardown: the bucket's lifecycle rule expires `xplane-*` objects after 30 days.

{{< callout type="warning" >}}
**Pinned an old seed and it already restored?** `bootstrap` is immutable, so changing the
path is not enough. Recreate the database from the new seed:

```bash
flux suspend kustomization zitadel -n flux-system
kubectl delete helmrelease -n security zitadel
kubectl delete sqlinstance -n security xplane-zitadel
# commit the new objectStoreRecovery path, then:
flux resume kustomization zitadel -n flux-system
```

When ZITADEL is `Ready`, re-run `TM_CLOUD=gcp terramate -C opentofu/gcp/gke/init script run deploy`
so the IdP and OIDC steps converge.
{{< /callout >}}

## 2. Why the destination is always empty

CloudNativePG refuses to start a **restored** cluster whose destination WAL
archive is non-empty — a restore opens a new timeline that would collide with the
WALs already there:

```
barman-cloud-check-wal-archive: WAL archive check failed for server
xplane-zitadel-cnpg-cluster: Expected empty archive
```

This cannot happen on a normal rebuild: each cluster generation writes to its own
prefix, keyed by the XR uid, rather than reusing the bare
`xplane-<name>-cnpg-cluster/` name:

```
s3://<bucket>/
  xplane-zitadel-cnpg-cluster-a1b2c3d4/   generation N
  xplane-zitadel-cnpg-cluster-9f8e7d6c/   generation N+1, empty on create
  zitadel-20260902/                       frozen seed, read-only
```

A new generation's destination is empty because it never existed — there is
nothing to clear, on either cloud, for a cluster that restores or one that
bootstraps empty. Recovery is unaffected by any of this: it reads
`spec.objectStoreRecovery.path` explicitly and never touches a live archive.

{{< callout type="info" >}}
`scripts/ops/k8s/cnpg-prepare-restore.sh` still exists as an escape hatch for the cases
that still collide: a cluster pinned to an explicit `serverName`, an archive
left behind by a generation from before the per-uid prefixes, or a deliberate
reuse of a prefix. It
refuses to clear a live archive unless the named seed actually holds a base
backup — read the script's header for the guard and the two failure modes
("could not check" vs "empty") it distinguishes.
{{< /callout >}}

## 3. Force the bootstrap

`bootstrap` is **immutable on an existing CloudNativePG cluster**. An existing
database will never re-bootstrap, no matter what the claim says, so recovery only
happens on creation:

```bash
kubectl delete cluster.postgresql.cnpg.io -n security xplane-zitadel-cnpg-cluster
kubectl delete pvc -n security xplane-zitadel-cnpg-cluster-1
```

Delete the **PVC as well**. A surviving volume means CloudNativePG reuses it and
skips the restore entirely — which looks like success and is not.

Crossplane then recreates the cluster, and this is what proves the wiring:

```bash
kubectl get cluster.postgresql.cnpg.io -n security \
  xplane-zitadel-cnpg-cluster -o jsonpath='{.spec.bootstrap}'
# {"recovery":{"database":"app","owner":"app","source":"zitadel-20261127-609288c0"}}
```

The restored directory's client secrets match the stores' copies only if both come
from the same directory. They self-heal on the next deploy: `zitadel-oidc-clients.sh sync`
probes each stored secret against ZITADEL's token endpoint, and with `--apply` rotates any it
rejects (`[rotated]`), writes the new one to the store and OpenBao, and restarts its consumers.
A dry run lists them as `[stale  ]`.

## 4. Verify against a baseline, not against a feeling

A cluster reporting *"in healthy state"* only means Postgres started. Capture the
application's own state **before** deleting anything, and compare after:

```bash
# before
./scripts/provision/zitadel-oidc-clients.sh ...   # or the ZITADEL API directly
```

Compare users, OIDC apps, project roles, user grants and identity providers. A
good restore matches on all five — for example:

| | before | after |
|---|---|---|
| users | 3 | 3 |
| OIDC apps | grafana, headlamp, flux-ui, headlamp-proxy, harbor | identical |
| project roles | admin, backend, frontend, data | identical |
| grants | one admin grant | identical |
| identity providers | Google Workspace | identical |

## Rotating the seed

Refresh it when the database changes meaningfully — new OAuth apps, a schema
migration, significant user growth. Re-run `scripts/ops/k8s/cnpg-promote-seed.sh` (if
`--seed` is omitted it defaults to the claim name with any `xplane-` prefix
removed, plus today's date) and update `path`. The old prefix costs a few tens
of megabytes; keep it until the new one has been restored from at least once.

## Related

- [Teardown]({{< relref "/docs/get-started/gcp/teardown.md" >}}) — the backup
  bucket must **survive** a teardown, or the next build has nothing to restore from
- [ADR-0024]({{< relref "/docs/decisions/0024-identity-provider-per-cloud.md" >}}) —
  why each cloud runs its own ZITADEL, and why that makes restore matter
