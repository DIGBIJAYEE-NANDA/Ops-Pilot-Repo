# OpsPilot Terraform (local Minikube)

Minimal, honest Terraform for Phase 5. It provisions **only**:

- the `opspilot` namespace, and
- the `opspilot-config` ConfigMap (non-secret configuration).

Everything else — PostgreSQL, backend, frontend, Prometheus, Grafana,
OpenSearch, postgres-exporter, PVCs, and the Secret — is deployed with
Kustomize from [`../k8s/`](../k8s/README.md). Terraform here proves the
workflow against a local cluster without duplicating every manifest in
HCL; it is not a full-stack provisioner and not a production setup.

> **Status:** this configuration has **not been applied** — no cluster
> was available when it was written. It needs a running Minikube and
> the Terraform CLI, and `terraform init` needs network access to
> download the `hashicorp/kubernetes` provider.

## Prerequisites

- [Terraform](https://developer.hashicorp.com/terraform/install) >= 1.5
- A running Minikube cluster (`minikube start`) with a `minikube`
  context in `~/.kube/config`

## Usage

```sh
cd terraform
cp terraform.tfvars.example terraform.tfvars   # optional; defaults work
terraform init
terraform plan
terraform apply
```

Then deploy the actual stack:

```sh
# create the Secret first (see ../k8s/README.md), then:
kubectl apply -k ../k8s/
```

## Ownership caveat

The `opspilot-config` ConfigMap is defined both here and in
`../k8s/configmap.yaml` (same name, same values). Applying both is
fine — the second apply updates the same object — but keep the values
in sync when you change one, and decide which tool owns it long-term.

**Do not run `terraform destroy` while the Kustomize stack is live:**
destroying the namespace deletes every workload, PVC, and Secret in
it, not just the two objects Terraform created.

## Notes

- No secrets are managed by Terraform, and none belong in
  `terraform.tfvars`. State files are git-ignored; never commit them.
- Variables (`variables.tf`): `kubeconfig_path`, `kube_context`,
  `namespace`, `cors_origins`, `ollama_model`, `ollama_enabled`,
  Ollama switches default to `false` because Ollama is
  an optional, heavy add-on (`../k8s/optional/`).
