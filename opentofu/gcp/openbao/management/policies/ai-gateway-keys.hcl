# ai-gateway's own store (SecretStore ai-gateway/ai-gateway-keys): writes the generated client
# keys where their owners read them. One prefix. `external-secrets` stays read-only.
path "platform/data/ai-gateway/clients/*" {
  capabilities = ["create", "update", "read", "delete"]
}

path "platform/metadata/ai-gateway/clients/*" {
  capabilities = ["create", "update", "read", "delete", "list"]
}

path "auth/token/lookup-self" {
  capabilities = ["read"]
}

path "auth/token/renew-self" {
  capabilities = ["update"]
}
