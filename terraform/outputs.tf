output "namespace" {
  description = "The OpsPilot namespace managed by Terraform."
  value       = kubernetes_namespace_v1.opspilot.metadata[0].name
}

output "config_map_name" {
  description = "Name of the non-secret ConfigMap managed by Terraform."
  value       = kubernetes_config_map_v1.opspilot_config.metadata[0].name
}

output "next_steps" {
  description = "How to deploy the rest of the stack."
  value       = "Create the Secret from ../k8s/secret.example.yaml, then run: kubectl apply -k ../k8s/"
}
