locals {
  registry = "${var.location}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.models.repository_id}"
  workflow = "${var.github_repository}/.github/workflows/model-weights.yaml@refs/heads/main"
}

resource "google_project_service" "artifactregistry" {
  project            = var.project_id
  service            = "artifactregistry.googleapis.com"
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "models" {
  # checkov:skip=CKV_GCP_84:Google-managed encryption is sufficient for public model weights; a CMEK would add key-policy overhead on every node and Kyverno pull.
  project       = var.project_id
  location      = var.location
  repository_id = "xplane-models"
  description   = "Signed model weights images, copied from ECR by ai-native-ref's CI"
  format        = "DOCKER"
  labels        = var.labels

  docker_config {
    immutable_tags = true
  }

  lifecycle {
    prevent_destroy = true
  }
  depends_on = [google_project_service.artifactregistry]
}

# Its own pool: opentofu/gcp/openbao/lineage's pool admits cloud-native-ref only.
resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "github-model-weights"
  display_name              = "GitHub model weights"
  description               = "Federates ${local.workflow}"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  # checkov:skip=CKV_GCP_125:False positive. attribute_condition pins assertion.repository, assertion.job_workflow_ref, and assertion.ref to refs/heads/main; Checkov does not evaluate interpolated conditions.
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  display_name                       = "GitHub"

  attribute_mapping   = { "google.subject" = "assertion.sub" }
  attribute_condition = "assertion.repository == \"${var.github_repository}\" && assertion.job_workflow_ref == \"${local.workflow}\" && assertion.ref == \"refs/heads/main\""

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

# Dedicated SA impersonated via WIF so CI mints a standard OAuth2 access_token
# (Direct WIF STS tokens hit 403 / short TTLs during 16.4 GB copies).
resource "google_service_account" "push" {
  project      = var.project_id
  account_id   = "xplane-model-weights-push"
  display_name = "Model weights CI pusher"
}

resource "google_service_account_iam_member" "wif" {
  service_account_id = google_service_account.push.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principal://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/subject/repo:${var.github_repository}:ref:refs/heads/main"
}

# On this repository, not the project. Writer cannot delete.
resource "google_artifact_registry_repository_iam_member" "push" {
  project    = var.project_id
  location   = google_artifact_registry_repository.models.location
  repository = google_artifact_registry_repository.models.name
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.push.email}"
}
