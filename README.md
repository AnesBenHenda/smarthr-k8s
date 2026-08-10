# SmartHR — Kubernetes & Helm

Kubernetes manifests and Helm chart for deploying the SmartHR microservices platform.

---

## Repository Structure

```
smarthr-k8s/
├── k8s/                    # Raw Kubernetes manifests
│   ├── namespace/
│   ├── configmap/
│   ├── secrets/
│   ├── postgres/
│   ├── redis/
│   ├── jobs/               # DB seed job
│   ├── auth-service/
│   ├── employee-service/
│   ├── operations-service/
│   ├── recruitment-service/
│   ├── document-service/
│   ├── dashboard-service/
│   ├── frontend/
│   ├── ingress/
│   ├── kind-config.yaml    # Local kind cluster config
│   └── applycmds.txt       # Ordered apply commands
└── helm/
    ├── smarthr/            # Helm chart
    │   ├── templates/
    │   ├── Chart.yaml
    │   ├── values.yaml         # Base values
    │   ├── values-dev.yaml
    │   ├── values-stage.yaml
    │   └── values-prod.yaml
    ├── smarthr.crt         # TLS certificate (self-signed, dev only)
    └── smarthr.key         # TLS private key — never commit real keys
```

---

## Prerequisites

- [kubectl](https://kubernetes.io/docs/tasks/tools/)
- [Helm 3](https://helm.sh/docs/intro/install/)
- [kind](https://kind.sigs.k8s.io/) (for local development)
- A running Kubernetes cluster

---

## Quick Start — Local (kind)

```bash
# Create a local cluster
kind create cluster --config k8s/kind-config.yaml

# Install NGINX Ingress Controller
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/main/deploy/static/provider/kind/deploy.yaml

# Add the domain to /etc/hosts
echo "127.0.0.1 dev.smarthr.example.com" | sudo tee -a /etc/hosts
```

Then deploy using either [raw manifests](#raw-manifests) or [Helm](#helm-chart).

---

## Raw Manifests

Apply resources in order:

```bash
kubectl apply -f k8s/namespace/namespace.yaml
kubectl apply -f k8s/configmap/configmap.yaml
kubectl apply -f k8s/secrets/secrets.yaml
kubectl apply -f k8s/postgres/postgres.yaml
kubectl apply -f k8s/jobs/seed-job.yaml
kubectl apply -f k8s/redis/redis.yaml
kubectl apply -f k8s/auth-service/auth-service.yaml
kubectl apply -f k8s/employee-service/employee-service.yaml
kubectl apply -f k8s/operations-service/operations-service.yaml
kubectl apply -f k8s/recruitment-service/recruitment-service.yaml
kubectl apply -f k8s/document-service/document-service.yaml
kubectl apply -f k8s/dashboard-service/dashboard-service.yaml
kubectl apply -f k8s/frontend/frontend.yaml
kubectl apply -f k8s/ingress/ingress.yaml
```

> See [`k8s/applycmds.txt`](k8s/applycmds.txt) for the full reference.

---

## Helm Chart

See the [Helm README](helm/README.md) for full usage.

**Dev (quick install):**

```bash
helm upgrade --install smarthr helm/smarthr \
  -f helm/smarthr/values.yaml \
  -f helm/smarthr/values-dev.yaml \
  --namespace smarthr --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key> \
  --set secrets.jwtSecret=<jwt_secret>
```

---

## Secrets

**Never commit real secret values.**

- For raw manifests: replace the placeholder base64 values in `k8s/secrets/secrets.yaml` locally and keep the file out of version control, or use an external secrets manager.
- For Helm: pass secrets via `--set` flags or a local `secrets.override.yaml` (excluded by `.gitignore`).

---

## Services

| Service | Port | Description |
|---|---|---|
| auth-service | 5000 | Authentication & JWT |
| employee-service | 5000 | Employees & departments |
| operations-service | 5000 | Leave & attendance |
| recruitment-service | 5000 | Job postings & applications |
| document-service | 5000 | Document uploads |
| dashboard-service | 5000 | Analytics & health endpoints |
| frontend | 80 | React SPA |
| postgres | 5432 | PostgreSQL database |
| redis | 6379 | Redis cache |
