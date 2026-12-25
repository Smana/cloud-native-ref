output "registry" {
  description = "Equals the cluster variable model_registry on gcp-0; ai-native-ref's repository variable GCP_MODEL_REGISTRY"
  value       = local.registry
}

output "workload_identity_provider" {
  description = "ai-native-ref's repository variable GCP_MODEL_WIF_PROVIDER"
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "push_service_account" {
  description = "ai-native-ref's repository variable GCP_MODEL_PUSH_SA"
  value       = google_service_account.push.email
}
