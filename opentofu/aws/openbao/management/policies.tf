# Platform policies live in the root namespace alongside the mounts and auth
# methods they govern. A policy binds only within the namespace it is created
# in, so co-locating them is what makes a single operator login workable.
#
# The previous layout got this wrong in a way that was invisible:
# `vault_namespace.admin.namespace` is the *parent* of `admin` — an empty
# string, i.e. root — so these policies were written to root while the AppRole
# roles referencing them by name were created in `admin`. Policy names resolve
# within the token's own namespace, so `snapshot-agent` tokens carried no
# capabilities at all. `path` and `path_fq` agree for a single-level namespace,
# which is what let it hide.

# Platform administrators
resource "vault_policy" "admin" {
  name   = "admin"
  policy = file("policies/admin.hcl")
}

# Creating snapshots. Grants on `sys/storage/raft/*`, a restricted endpoint
# callable only from the root namespace.
resource "vault_policy" "snapshot" {
  name   = "snapshot"
  policy = file("policies/snapshot.hcl")
}

# Cert manager
resource "vault_policy" "cert_manager" {
  name   = "cert-manager"
  policy = file("policies/cert-manager.hcl")
}

# PKI administration. templatefile rather than file: the paths have to track
# var.pki_mount_path so the policy cannot drift from the mount it governs.
resource "vault_policy" "pki_admin" {
  name = "pki-admin"
  policy = templatefile("policies/pki-admin.hcl", {
    pki_mount = var.pki_mount_path
  })
}

# Full control of the two Stage 2 secret mounts and the `agents` mount (SP2
# P38). Held by the OIDC admin group alongside `admin` and `pki-admin`; see
# oidc.tf.
#
# `admin` deliberately grants no secret path and could not reach one anyway --
# it is a root-namespace policy and, until Stage 2, the only kv-v2 mount holding
# anything was in the `app` namespace.
resource "vault_policy" "secrets_admin" {
  name   = "secrets-admin"
  policy = file("policies/secrets-admin.hcl")
}

# External Secrets' read-only identity over both Stage 2 mounts.
#
# Created here, but attached to the per-cluster JWT role in each cluster's
# `configure` stack -- a different Terraform state, which is why the reference
# there is by NAME. That is the same shape `cert-manager` and `snapshot` already
# use, and name drift is the risk it carries: the name is `external-secrets` in
# both places.
resource "vault_policy" "external_secrets" {
  name   = "external-secrets"
  policy = file("policies/external-secrets.hcl")
}

# agent-system's own store (SP1 S9): the `agents` mount only (SP2 P38).
# Attached to the `agents-secrets` JWT role in eks/configure by NAME, like
# `external-secrets`.
resource "vault_policy" "agents_secrets" {
  name   = "agents-secrets"
  policy = file("policies/agents-secrets.hcl")
}

# The merge-gate SecretStore (SP3): the `merge-gate` mount only (R44). Bound to the JWT role
# `merge-gate-secrets` in eks/configure by name.
resource "vault_policy" "merge_gate_secrets" {
  name   = "merge-gate-secrets"
  policy = file("policies/merge-gate-secrets.hcl")
}

# ai-gateway's own store (SecretStore ai-gateway/ai-gateway-keys): writes generated client keys
# under `platform/ai-gateway/clients/` only. Bound to the JWT role `ai-gateway-keys` in
# eks/configure by name.
resource "vault_policy" "ai_gateway_keys" {
  name   = "ai-gateway-keys"
  policy = file("policies/ai-gateway-keys.hcl")
}
