# SmartHR — Kubernetes & Helm

Kubernetes manifests and Helm chart for deploying the SmartHR microservices platform, with HashiCorp Vault for secrets management and ArgoCD for GitOps-based deployments.

---

## Repository Structure

```
smarthr-k8s/
├── argo-server/                # ArgoCD Application manifests
│   ├── dev-application.yaml
│   ├── stage-application.yaml
│   ├── prod-application.yaml
│   └── metrics-server.yaml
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
├── helm/
│   ├── smarthr/                # Helm chart
│   │   ├── templates/
│   │   ├── Chart.yaml
│   │   ├── values.yaml         # Base values
│   │   ├── values-dev.yaml
│   │   ├── values-stage.yaml
│   │   └── values-prod.yaml
│   ├── README.md
│   ├── SECURITY.md             # Security model documentation
│   └── smarthr.crt             # Self-signed TLS cert (dev only, no sensitive data)
└── screenshots/                # Deployment verification screenshots (per-env resources,
                                 # NetworkPolicies, securityContext, PVCs, Vault, ArgoCD)
```

---

## Prerequisites

- [kubectl](https://kubernetes.io/docs/tasks/tools/)
- [Helm 3](https://helm.sh/docs/intro/install/)
- [kind](https://kind.sigs.k8s.io/) (for local development)
- A running Kubernetes cluster
- [Vault](https://developer.hashicorp.com/vault/docs/install) with the Kubernetes auth method enabled, for dev-environment secrets injection
- [ArgoCD](https://argo-cd.readthedocs.io/en/stable/getting_started/), for GitOps deployment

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

Then deploy using [raw manifests](#raw-manifests), [Helm](#helm-chart), or [ArgoCD](#argocd-gitops-deployment).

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

> Secrets shown here via `--set` are for manual installs only. In the dev cluster, secrets are instead injected by Vault Agent (see [Secrets](#secrets) below) and these flags aren't needed.

---

## Secrets

Two secrets workflows are supported.

### Native Kubernetes Secrets (manual / non-Vault environments)

- `k8s/secrets/secrets.yaml` contains **placeholder** base64 values only. Replace them locally before applying and do not commit the modified file.
- For Helm: pass secrets via `--set` flags at install time. A local `secrets.override.yaml` is excluded by `.gitignore` if you prefer a file-based approach locally.
- For production without Vault: use an external secrets manager (AWS Secrets Manager + External Secrets Operator). The Helm chart supports `secrets.existingSecret` to reference a pre-existing secret.

### HashiCorp Vault (dev environment)

The dev environment uses **Vault Agent injection** instead of native Secrets — pods never receive secrets via K8s `Secret` objects; the Vault Agent sidecar fetches them directly from Vault and writes them to an in-memory volume.

- Workloads authenticate to Vault via the `smarthr-dev` Kubernetes auth role, scoped to the `smarthr` service account in the `dev` namespace.
- Enable injection on a pod by adding the standard Vault Agent annotations to its template (`vault.hashicorp.com/agent-inject: "true"`, `vault.hashicorp.com/role: "smarthr-dev"`, plus one `agent-inject-secret-*` annotation per secret path).
- Vault itself is currently reached via `kubectl port-forward`; a stable Ingress-based path (via the AWS Load Balancer Controller) is planned so it doesn't require local port-forwarding.
- See `screenshots/vault-cluster.png` and `screenshots/vault-secrets.png` for the running setup.

**Never commit real secret values**, whether using native Secrets or any Vault policy/role definitions with embedded credentials.

---

## ArgoCD GitOps Deployment

`Application` manifests live in this repo under `argo-server/`, one per environment, plus a `metrics-server.yaml` for cluster metrics:

| Manifest | Environment | Sync policy |
|---|---|---|
| `argo-server/dev-application.yaml` | dev | Automated (prune + selfHeal) |
| `argo-server/stage-application.yaml` | staging | Automated (prune + selfHeal) |
| `argo-server/prod-application.yaml` | prod | Manual sync only |

ArgoCD watches this repo and reconciles cluster state automatically for dev/staging, while production changes require an explicit sync as an extra safety gate.

To register an environment with ArgoCD:

```bash
kubectl apply -n argocd -f argo-server/dev-application.yaml
```

ArgoCD itself is currently reached via `kubectl port-forward` (see the note in [Secrets](#secrets) about moving both ArgoCD and Vault behind a stable Ingress).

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
