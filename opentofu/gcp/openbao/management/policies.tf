# The cert-manager, snapshot and agents-secrets policies below are GCP's own. The Stage 2
# policies -- admin, pki-admin, secrets-admin, external-secrets and the per-app
# ones -- come from the shared module in store-of-record.tf, the same set AWS
# defines inline.
#
# `templatefile` rather than `file` so the granted path is derived from the mount
# and role that actually exist, instead of being restated as a literal that
# nothing checks. See policies/cert-manager.hcl.tftpl.
resource "vault_policy" "cert_manager" {
  name = "cert-manager"

  policy = templatefile("${path.module}/policies/cert-manager.hcl.tftpl", {
    mount = vault_mount.pki.path
    role  = vault_pki_secret_backend_role.cert_manager.name
  })
}

# Creating raft snapshots. Grants on sys/storage/raft/*, a restricted endpoint
# callable only from the root namespace -- see auth.tf. Plain file() rather
# than templatefile like cert_manager above: the granted path is a literal,
# cloud-neutral raft endpoint with no mount or role to derive it from.
resource "vault_policy" "snapshot" {
  name   = "snapshot"
  policy = file("${path.module}/policies/snapshot.hcl")
}

# agent-system's own store (SP1 S9, SP2 P38): the `agents` mount only. Attached
# to the `agents-secrets` role on jwt/gcp-0 by NAME, like `external-secrets`.
resource "vault_policy" "agents_secrets" {
  name   = "agents-secrets"
  policy = file("${path.module}/policies/agents-secrets.hcl")
}

# The merge-gate SecretStore (SP3): the `merge-gate` mount only (R44). Attached to the
# `merge-gate-secrets` role on jwt/gcp-0 by NAME, like `agents-secrets`.
resource "vault_policy" "merge_gate_secrets" {
  name   = "merge-gate-secrets"
  policy = file("${path.module}/policies/merge-gate-secrets.hcl")
}

# ai-gateway's own store (SecretStore ai-gateway/ai-gateway-keys): writes generated client keys
# under `platform/ai-gateway/clients/` only. Attached to the `ai-gateway-keys` role on jwt/gcp-0
# by NAME, like `agents-secrets`.
resource "vault_policy" "ai_gateway_keys" {
  name   = "ai-gateway-keys"
  policy = file("${path.module}/policies/ai-gateway-keys.hcl")
}
