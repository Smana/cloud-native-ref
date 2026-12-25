# Who reads the weights images (opentofu/gcp/model-registry, applied before this stack): the nodes,
# to pull, and Kyverno, to check signatures. On that repository, never on the project.
locals {
  model_registry_readers = {
    nodes = "serviceAccount:${module.gke.service_account}"
    # `projects/` takes the NUMBER, `workloadIdentityPools/` the ID (see iam.tf).
    kyverno = join("", [
      "principal://iam.googleapis.com/projects/${data.google_project.this.number}",
      "/locations/global/workloadIdentityPools/${var.project_id}.svc.id.goog",
      "/subject/ns/security/sa/kyverno-admission-controller",
    ])
  }
}

resource "google_artifact_registry_repository_iam_member" "model_registry_read" {
  for_each = local.model_registry_readers

  project    = var.project_id
  location   = "europe-west4"
  repository = "xplane-models"
  role       = "roles/artifactregistry.reader"
  member     = each.value

  depends_on = [module.gke]
}
