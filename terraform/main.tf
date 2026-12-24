# OpsPilot — Terraform for local Minikube (Phase 5).
#
# Scope is deliberately small and honest: Terraform manages ONLY the
# opspilot namespace and the non-secret opspilot-config ConfigMap.
# The full stack (workloads, services, PVCs, secrets) is deployed
# with Kustomize — see ../k8s/README.md. This proves the Terraform
# workflow against a local cluster without duplicating every manifest
# in HCL.
#
# NOTE: if you apply both this and `kubectl apply -k ../k8s/`, the
# ConfigMap is defined in both places (k8s/configmap.yaml). Keep the
# values in sync, or let one tool own it: apply Terraform first for
# namespace+config, and expect Kustomize to update the same objects
# in place. Do not run `terraform destroy` while the Kustomize stack
# is live — it would delete the namespace and everything in it.

terraform {
  required_version = ">= 1.5"

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.30"
    }
  }
}

provider "kubernetes" {
  config_path    = var.kubeconfig_path
  config_context = var.kube_context
}

resource "kubernetes_namespace_v1" "opspilot" {
  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of"    = "opspilot"
      "app.kubernetes.io/managed-by" = "terraform"
    }
  }
}

# Non-secret configuration only — mirrors the opspilot-config
# ConfigMap in ../k8s/configmap.yaml. Secrets are never managed here.
resource "kubernetes_config_map_v1" "opspilot_config" {
  metadata {
    name      = "opspilot-config"
    namespace = kubernetes_namespace_v1.opspilot.metadata[0].name
    labels = {
      "app.kubernetes.io/part-of" = "opspilot"
    }
  }

  data = {
    POSTGRES_DB              = "opspilot"
    POSTGRES_USER            = "opspilot"
    CORS_ORIGINS             = var.cors_origins
    PROMETHEUS_URL           = "http://prometheus:9090"
    OPENSEARCH_URL           = "http://opensearch:9200"
    LOG_SHIPPING_ENABLED     = "true"
    NOTIFICATION_WEBHOOK_URL = ""
    OLLAMA_URL               = "http://ollama:11434"
    OLLAMA_MODEL             = var.ollama_model
    OLLAMA_ENABLED           = tostring(var.ollama_enabled)
  }
}
