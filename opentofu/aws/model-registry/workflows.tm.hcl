script "destroy" {
  name        = "Model registry destroy (never)"
  description = "Registries outlive clusters; their repositories also carry prevent_destroy"
  job {
    commands = [["bash", "-c", "echo '[skip] ${terramate.stack.path.relative}: model registries outlive clusters'"]]
  }
}
