stack {
  name        = "GCP model registry"
  description = "Artifact Registry repository for signed model weights, and the CI identity that writes it. Persistent -- never destroyed by the default destroy script"
  id          = "a9190e74-4f8a-48af-825f-8b3bb1cc68e8"
  tags        = ["gcp", "model-registry", "persistent", "opt-in"]
}
