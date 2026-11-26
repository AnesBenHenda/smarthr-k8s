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
│   ├── metrics-server.yaml
│   ├── eso-dev.yaml            # External Secrets Operator (wave -1)
│   ├── monitoring-dev.yaml     # kube-prometheus-stack (wave 0)
│   ├── monitoring-extras-dev.yaml  # Plain manifests from monitoring/dev/ (wave 2)
│   ├── loki-dev.yaml           # Loki (wave 1)
│   ├── fluent-bit-dev.yaml     # Fluent Bit (wave 2)
│   ├── jaeger-dev.yaml         # Jaeger (wave 1)
│   └── agent-dev.yaml          # AI incident agent (helm/incident-agent)
├── monitoring/
│   ├── values-dev.yaml         # kube-prometheus-stack values (Prometheus + Grafana)
│   ├── loki-values-dev.yaml    # Loki SingleBinary values
│   ├── fluent-bit-values-dev.yaml  # Fluent Bit DaemonSet values
│   ├── jaeger-values-dev.yaml  # Jaeger all-in-one values
│   └── dev/
│       ├── rules/              # PrometheusRule (SmartHR alerts)
│       ├── servicemonitors/    # ServiceMonitors (ingress-nginx, postgres, redis)
│       ├── exporters/          # postgres_exporter and redis_exporter
│       ├── eso/                # ESO SecretStore + ExternalSecret
│       ├── dashboards/         # Grafana dashboard ConfigMaps
│       └── networkpolicies/    # Default-deny + allow rules for monitoring/logging/tracing
├── docs/
│   ├── observability-audit.md
│   ├── observability-progress.md
│   ├── agent-integration.md    # Cluster facts and contract for the incident agent
│   ├── agent/                  # Incident agent PRD, decisions, progress
│   └── otel-followups.md       # App-side SDK changes required for tracing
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
│   │   ├── values.yaml         # Base values (stage/prod defaults)
│   │   ├── values-dev.yaml
│   │   ├── values-stage.yaml
│   │   └── values-prod.yaml
│   ├── incident-agent/         # Helm chart for the AI incident agent (dev only)
│   ├── README.md
│   ├── SECURITY.md             # Security model documentation
│   └── smarthr.crt             # Self-signed TLS cert (dev only, no sensitive data)
├── incident-agent/             # Agent source (Python), evals, postmortem corpus, Dockerfile
└── screenshots/                # Deployment verification screenshots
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
# Create a local cluster (single node "smarthr-dev", context kind-smarthr-dev;
# one node fits the 8 GB low-memory profile)
kind create cluster --config k8s/kind-config.yaml

# Install NGINX Ingress Controller (pinned) and enable its Prometheus metrics,
# which are off by default in v1.15; the SmartHR ingress alerts depend on them
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.15.0/deploy/static/provider/kind/deploy.yaml
kubectl patch deployment ingress-nginx-controller -n ingress-nginx --type=json \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--enable-metrics=true"}]'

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

- Workloads authenticate to Vault via the `smarthr-dev` Kubernetes auth role, scoped to the `smarthr-sa` service account in the `dev` namespace (the chart's `{{ .Release.Name }}-sa`, release `smarthr`). In dev, ESO uses the same role and service account to sync `smarthr-vault-secrets`.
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

---

## Observability (dev)

The dev environment includes a full observability stack for the AI incident agent. All components are deployed via ArgoCD with sync waves; nothing requires manual `kubectl apply`.

### What runs where

| Component | Namespace | Purpose |
|---|---|---|
| Prometheus + Grafana | `monitoring` | Metrics, dashboards, alerts |
| Loki | `logging` | Log aggregation |
| Fluent Bit | `logging` | Log shipping from all pods |
| Jaeger | `tracing` | Distributed traces |
| ESO | `external-secrets` | Vault → K8s Secret sync |

> **Alertmanager is intentionally disabled.** Alerts are routed to the AI incident agent rather than a notification gateway.

### Port-forward commands

```bash
# Grafana UI (dashboards + Loki/Jaeger explore)
kubectl port-forward -n monitoring svc/monitoring-dev-grafana 3000:80
# Open: http://localhost:3000  (admin / see grafana-admin secret)

# Prometheus UI (PromQL, targets, rules)
kubectl port-forward -n monitoring svc/monitoring-prometheus 9090:9090
# Open: http://localhost:9090

# Jaeger UI (trace search)
kubectl port-forward -n tracing svc/jaeger-collector 16686:16686
# Open: http://localhost:16686

# Scale Grafana to 0 when not in use (saves ~270 Mi with its sidecars).
# selfHeal would undo a plain scale, so pause it on monitoring-dev first:
kubectl patch application monitoring-dev -n argocd --type=merge \
  -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":false}}}}'
kubectl scale deploy -n monitoring monitoring-dev-grafana --replicas=0
# Note: auto-sync still runs on every new commit to the tracked branch and
# brings Grafana back. To restore Grafana and self-heal, re-apply the app:
kubectl apply -n argocd -f argo-server/monitoring-dev.yaml
```

### Chaos tests and the 1-node kind cluster

- The local cluster is a **single kind node** (`k8s/kind-config.yaml`); there is
  room for SmartHR plus the observability stack (about 1.2 GB) only on one node.
- `smarthr-dev` has `selfHeal: true`, so ArgoCD reverts manual chaos faults
  within seconds. **Pause self-heal before a chaos test** and restore it after:

```bash
kubectl patch application smarthr-dev -n argocd --type=merge \
  -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":false}}}}'
# ... run the scenario from docs/agent-integration.md section 6 ...
kubectl patch application smarthr-dev -n argocd --type=merge \
  -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
```

  Don't push to the tracked branch during a test: a new revision triggers
  auto-sync and undoes the fault. The agent contract (URLs, alert and log labels,
  all chaos commands) is in `docs/agent-integration.md`.

### Example queries

**PromQL (Prometheus / Grafana)**

```promql
# Services with active restarts
rate(kube_pod_container_status_restarts_total{namespace="dev"}[5m]) > 0

# 5xx error rate by service
sum by (service) (rate(nginx_ingress_controller_requests{namespace="dev",status=~"5.."}[5m]))

# p95 latency across all dev services
histogram_quantile(0.95, sum by (le) (rate(nginx_ingress_controller_request_duration_seconds_bucket{namespace="dev"}[5m])))

# OOMKilled pods
kube_pod_container_status_last_terminated_reason{namespace="dev",reason="OOMKilled"}
```

**LogQL (Loki / Grafana Explore)**

```logql
# All errors in dev namespace (services log `levelname`, not `level`)
{namespace="dev"} | json | levelname="ERROR"

# Auth service logs
{namespace="dev", app="smarthr-auth"} | json

# Logs for a specific trace ID (once OTEL SDK is wired up)
{namespace="dev"} | json | trace_id="<id>"
```

---

## AI Incident Agent (dev)

A read-only triage agent in namespace `incident-agent`. It polls Prometheus
(`/api/v1/alerts`) for firing `Smarthr*` alerts in `dev`, investigates with read-only tools
(PromQL, pod status, events, Loki logs, Jaeger traces, postmortem search) and writes a
report (console + `/tmp/agent/reports` in the pod). Details: `docs/agent/PRD.md`,
`docs/agent/DECISIONS.md`, `docs/agent/progress.md`.

| Piece | Where |
|---|---|
| Source, tests, evals, corpus | `incident-agent/` (`make test`, `make demo`, `make eval`) |
| Image | `incident-agent:<git sha>`, built locally and loaded into kind (no registry) |
| Chart | `helm/incident-agent` (`values-dev.yaml` only) |
| Argo Application | `argo-server/agent-dev.yaml` -> namespace `incident-agent` |
| Access | `Role` in `dev`: get/list `pods`, `pods/log`, `events`; nothing else |
| Network | default-deny; egress DNS, Prometheus 9090, Loki 3100, Jaeger 16686, API 6443, plus the LLM endpoint for the chosen provider |

**LLM provider.** `config.llm.provider` in `helm/incident-agent/values-dev.yaml`:
`none` (default: no LLM, every alert gets a raw-alert report), `openrouter` (free models
only; needs `externalSecret.enabled: true` and the Vault secret below), or `ollama` (host
model; do not run it next to kind on an 8 GB laptop).

**Build and load an image** (after committing `incident-agent/`):

```bash
cd incident-agent
make image            # tags incident-agent:<short sha>; refuses a dirty tree
make kind-load        # loads into the running nodes of kind cluster "smarthr"
# then set image.tag in helm/incident-agent/values-dev.yaml, commit, push
```

**Vault secret (only for OpenRouter).** Placeholders only; run these yourself:

```bash
vault kv put secret/smarthr/agent OPENROUTER_API_KEY=<your-openrouter-key>
vault policy write smarthr-agent-dev - <<'HCL'
path "secret/data/smarthr/agent" { capabilities = ["read"] }
HCL
vault write auth/kubernetes/role/smarthr-agent-dev \
  bound_service_account_names=incident-agent \
  bound_service_account_namespaces=incident-agent \
  policies=smarthr-agent-dev ttl=1h
```

**Check it**

```bash
kubectl get pods,svc,networkpolicy -n incident-agent
kubectl logs -n incident-agent deploy/incident-agent --tail=50
SA=system:serviceaccount:incident-agent:incident-agent
kubectl auth can-i list pods -n dev --as=$SA        # yes
kubectl auth can-i delete pods -n dev --as=$SA      # no
kubectl auth can-i get secrets -n dev --as=$SA      # no
kubectl port-forward -n incident-agent svc/incident-agent 8000:8000
curl -X POST localhost:8000/alert -H 'Content-Type: application/json' \
  -d '{"labels":{"alertname":"SmarthrPodNotReady","namespace":"dev","pod":"<pod>","app":"smarthr-auth"}}'
```

