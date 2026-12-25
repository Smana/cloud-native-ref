# Offline: the provider is mocked. Run: tofu init -backend=false && tofu test
mock_provider "google" {
  # The provider validates service_account_id against the full resource name format.
  override_resource {
    target = google_service_account.push
    values = {
      name  = "projects/fixture-project/serviceAccounts/xplane-model-weights-push@fixture-project.iam.gserviceaccount.com"
      email = "xplane-model-weights-push@fixture-project.iam.gserviceaccount.com"
    }
  }
}

variables {
  project_id = "fixture-project"
}

run "one_workflow_writes_one_repository" {
  command = plan

  assert {
    condition     = google_artifact_registry_repository.models.docker_config[0].immutable_tags
    error_message = "tags must be immutable"
  }
  assert {
    condition     = strcontains(google_iam_workload_identity_pool_provider.github.attribute_condition, "Smana/ai-native-ref/.github/workflows/model-weights.yaml@refs/heads/main")
    error_message = "the pool must admit the model-weights workflow on main only"
  }
  assert {
    condition     = google_service_account_iam_member.wif.role == "roles/iam.workloadIdentityUser"
    error_message = "WIF must impersonate the dedicated push service account"
  }
  assert {
    condition     = google_artifact_registry_repository_iam_member.push.role == "roles/artifactregistry.writer"
    error_message = "CI writes; it never deletes"
  }
  assert {
    condition     = output.registry == "europe-west4-docker.pkg.dev/fixture-project/xplane-models"
    error_message = "registry must be what the cluster variable model_registry holds"
  }
}
