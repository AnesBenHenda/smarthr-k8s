# SmartHR — Kubernetes & Helm

Kubernetes manifests and Helm chart for deploying the SmartHR microservices platform.

---

## Repository Structure

```
smarthr-k8s/
├── k8s/                        # Raw Kubernetes manifests
│   ├── namespace/
│   ├── configmap/
│   ├── secrets/                # Placeholder values only — replace before applying
│   ├── postgres/
│   ├── redis/
│   ├── jobs/                   # DB seed job
│   ├── auth-service/
│   ├── employee-service/
│   ├── operations-service/
│   ├── recruitment-service/
│   ├── document-service/
│   ├── dashboard-service/
│   ├── frontend/
│   ├── ingress/
│   ├── kind-config.yaml        # Local kind cluster config
│   └── applycmds.txt           # Ordered apply commands
└── helm/
    ├── smarthr/                # Helm chart
    │   ├── templates/
    │   ├── Chart.yaml
    │   ├── values.yaml         # Base values
    │   ├── values-dev.yaml
    │   ├── values-stage.yaml
    │   └── values-prod.yaml
    ├── README.md
    ├── SECURITY.md             # Security model documentation
    └── smarthr.crt             # Self-signed TLS cert (dev only, no sensitive data)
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

See the [Helm README](helm/README.md) for full usage and the [Security Model](helm/SECURITY.md) for security controls.

**Dev (quick install):**

```bash
helm install smarthr-dev helm/smarthr \
  -f helm/smarthr/values.yaml \
  -f helm/smarthr/values-dev.yaml \
  --namespace dev --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key> \
  --set secrets.jwtSecret=<jwt_secret>
```

> Secrets are passed at install time and never stored in files. See [Secrets](#secrets) below.

---

## Secrets

**Never commit real secret values.**

- `k8s/secrets/secrets.yaml` contains **placeholder** base64 values only. Replace them locally before applying and do not commit the modified file.
- For Helm: pass secrets via `--set` flags at install time. A local `secrets.override.yaml` is excluded by `.gitignore` if you prefer a file-based approach locally.
- For production: use an external secrets manager (AWS Secrets Manager + External Secrets Operator). The Helm chart supports `secrets.existingSecret` to reference a pre-existing secret.

---

## Services

| Service | Description |
|---|---|
| auth-service | Authentication & JWT |
| employee-service | Employees & departments |
| operations-service | Leave & attendance |
| recruitment-service | Job postings & applications |
| document-service | Document uploads |
| dashboard-service | Analytics & health endpoints |
| frontend | React SPA |
| postgres | PostgreSQL database |
| redis | Redis cache |
