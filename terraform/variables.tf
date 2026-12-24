variable "kubeconfig_path" {
  description = "Path to the kubeconfig file for the local Minikube cluster."
  type        = string
  default     = "~/.kube/config"
}

variable "kube_context" {
  description = "Kubeconfig context to use. Minikube's default context is \"minikube\"; set to null to use the current context."
  type        = string
  default     = "minikube"
}

variable "namespace" {
  description = "Kubernetes namespace for OpsPilot."
  type        = string
  default     = "opspilot"
}

variable "cors_origins" {
  description = "Comma-separated CORS origins allowed by the backend."
  type        = string
  default     = "http://localhost:8080,http://localhost:5173,http://localhost:30080"
}

variable "ollama_model" {
  description = "Ollama model name the backend should use when LLM RCA is enabled."
  type        = string
  default     = "llama3.2:3b"
}

variable "ollama_enabled" {
  description = "Enable Ollama integration in the backend (requires the optional Ollama deployment; see ../k8s/optional/)."
  type        = bool
  default     = false
}

