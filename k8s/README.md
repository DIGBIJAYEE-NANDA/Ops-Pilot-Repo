# OpsPilot on Kubernetes (Minikube)

Kustomize manifests that run the same stack as `docker-compose.yml` on a
local [Minikube](https://minikube.sigs.k8s.io/) cluster: PostgreSQL 16,
FastAPI backend, React frontend, Prometheus, Grafana, OpenSearch
(single-node, dev-only), and postgres-exporter. Ollama (LLM root-cause
analysis) is an optional add-on under `optional/`.

> **Honest status:** these manifests are YAML-validated, but they have
> **not yet been tested on a real cluster in CI**. Expect first-run
> friction (image loading, resource pressure, probe timing) and treat
> this as a local-dev layout, not a production one.

## Prerequisites

- Minikube and `kubectl` installed
- Enough RAM for the VM: OpenSearch alone wants ~1.5 GiB; give Minikube
  at least 4 CPUs / 6 GiB if you can (`--cpus=4 --memory=6144`)

## 1. Start Minikube

```sh
minikube start --cpus=4 --memory=6144
```

## 2. Build the app images into Minikube

There is no registry; the backend/frontend images are built locally and
loaded into the cluster (`imagePullPolicy: IfNotPresent`). Either build
directly with Minikube:

```sh
minikube image build -t opspilot-backend:latest ./backend
minikube image build -t opspilot-frontend:latest ./frontend
```

or build with Docker and load the result:

```sh
docker build -t opspilot-backend:latest ./backend
docker build -t opspilot-frontend:latest ./frontend
minikube image load opspilot-backend:latest
minikube image load opspilot-frontend:latest
```

Note: the frontend image bakes `VITE_API_URL` (default
`http://localhost:8000`) into the JS bundle at build time, and the
browser calls that URL directly. Keep the backend port-forward below
running, or rebuild with a matching `--build-arg VITE_API_URL=...`.

## 3. Create the Secret

`secret.example.yaml` contains placeholders only and is **not** applied
by Kustomize. Copy it, fill in real values, and apply it yourself:

```sh
cp k8s/secret.example.yaml k8s/secret.yaml   # git-ignored; never commit
# edit k8s/secret.yaml — keep POSTGRES_PASSWORD, DATABASE_URL and
# DATA_SOURCE_NAME consistent with each other
kubectl apply -f k8s/secret.yaml
```

(The namespace must exist first if you apply the Secret before step 4:
`kubectl apply -f k8s/namespace.yaml`.)

## 4. Deploy

```sh
kubectl apply -k k8s/
kubectl get pods -n opspilot -w
```

OpenSearch is the slowest to become ready (a minute or more). The
backend tolerates Prometheus/OpenSearch being unavailable, same as in
Compose.

## 5. Reach the services

Frontend is a NodePort service:

```sh
minikube service frontend -n opspilot        # opens the UI
# or: http://$(minikube ip):30080
```

Everything else is ClusterIP; use port-forwards (one terminal each, or
background them):

```sh
kubectl port-forward -n opspilot svc/backend    8000:8000   # API, /docs, /health
kubectl port-forward -n opspilot svc/frontend   8080:8080   # UI at localhost:8080
kubectl port-forward -n opspilot svc/prometheus 9090:9090
kubectl port-forward -n opspilot svc/grafana    3000:3000   # admin / your secret password
kubectl port-forward -n opspilot svc/opensearch 9200:9200
```

The backend port-forward on `localhost:8000` is required for the
frontend to reach the API with the default `VITE_API_URL`.

## Optional: Ollama (LLM root-cause analysis)

Heavy: large image, multi-GB model download, slow CPU inference. Not
part of the default apply.

```sh
kubectl apply -k k8s/optional/
kubectl rollout status -n opspilot deployment/ollama

# Pull a model into the pod (stored on the ollama-data PVC):
kubectl exec -n opspilot deployment/ollama -- ollama pull llama3.2:3b
```

Then enable it in the backend config and restart the backend:

```sh
kubectl patch configmap opspilot-config -n opspilot --type merge \
  -p '{"data":{"OLLAMA_ENABLED":"true"}}'
kubectl rollout restart -n opspilot deployment/backend
```

`OLLAMA_MODEL` in `configmap.yaml` must match the model you pulled.

## Caveats

- **Not CI-tested on a real cluster yet.** YAML parses and Kustomize
  references resolve; runtime behaviour on Minikube is unverified.
- **OpenSearch security is disabled** (same dev-only setting as
  Compose): anyone who can reach port 9200 has full unauthenticated
  access to the logs. Local Minikube only — never shared/production.
- **Secrets** live in a plain Kubernetes Secret you create from
  `secret.example.yaml`. Never commit `k8s/secret.yaml` (it is
  git-ignored) or put real values in the example file.
- **No node-exporter / cAdvisor** in this layout (they need host
  access), so Prometheus scrapes the backend, itself, and
  postgres-exporter; the host CPU/memory/disk alert rules from Compose
  are omitted because they would have no data.
- Single replicas everywhere, small PVCs, no ingress/TLS — this is a
  learning/dev layout that mirrors Compose, not a production topology.

## Teardown

```sh
kubectl delete -k k8s/optional/   # if applied
kubectl delete -k k8s/
kubectl delete namespace opspilot # also removes PVCs and the Secret
```
