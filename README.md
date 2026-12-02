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
│   ├── agent/                  # Incident agent PRD, decisions, progress, TESTING, MAIL-SETUP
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

## Design rationale and the 8 GB RAM constraint

The whole dev environment runs on one 8 GB laptop: a single-node kind cluster, SmartHR,
the observability stack, the incident agent and, optionally, a host-side Ollama. That
limit shaped almost every tool choice below. Per-decision detail is in
`docs/agent/DECISIONS.md` (D-xx ids).

### Memory budget (dev)

| Part | Budget |
|---|---|
| Everything in the cluster | about 3.5 GB |
| Observability stack | at most 1.2 GB |
| Incident agent pod | 256Mi limit |
| Prometheus | 400Mi limit, 2d retention, 30 s scrape |
| Loki / Fluent Bit / Jaeger | 200Mi / 64Mi / 200Mi limits |

Every component sets requests and limits. SmartHR services run at 1 replica in dev, with
HPA and PDB disabled. The budget is a target; check real usage with `kubectl top pods -A`
and `free -m` before starting a heavy step.

### Why each tool

| Tool | Why it was chosen | What it replaced or ruled out |
|---|---|---|
| kind, one node | Runs locally, no cloud cost, one node avoids scheduler and control-plane overhead | Multi-node cluster, managed Kubernetes |
| ArgoCD | GitOps: everything deploys from Git, so the cluster state is reviewable and repeatable | Manual `kubectl apply` |
| kube-prometheus-stack | Prometheus plus ready-made kube-state-metrics and rule CRDs; the agent needs PromQL and the alert API | Hand-rolled Prometheus |
| Loki (single binary, filesystem) | Indexes only labels, so it is far lighter than a full-text log store | Elasticsearch (too heavy for 8 GB) |
| Fluent Bit | Tiny DaemonSet (64Mi limit) that ships container logs with Kubernetes metadata | Fluentd, Promtail-style heavier agents |
| Jaeger all-in-one (in-memory) | One small pod with OTLP ingest and a query API; traces are short-lived in dev anyway | Tempo or a Cassandra/Elasticsearch-backed Jaeger |
| Alertmanager on, Grafana off | Alertmanager (100Mi limit) pushes `Smarthr*` alerts to the agent immediately; Grafana costs about 250Mi when live, so it is the one that was switched off (D-56). Its config stays in Git | Grafana always on |
| ESO + Vault | Secrets come from Vault without committing them; ESO replaced Vault Agent sidecars in dev and saved about 512Mi (D-09) | Vault Agent injection per pod |
| BM25 for postmortem search | Runs inside the agent process with no extra service or embeddings (D-03, D-05) | Qdrant plus an embedding model |
| JSONL trace and Prometheus metrics for agent runs | No extra backing services (D-04) | Langfuse, which needs more than 1 GB of backing services |
| Free LLMs only (Ollama or OpenRouter `:free`) behind `llm.py` | No paid API; one value (`llm.provider`) switches provider. The in-cluster default is `none`, so no model loads next to kind (D-36) | An in-cluster Ollama, paid APIs |
| Token-overlap faithfulness check | Deterministic in CI and needs no second model call (D-27) | LLM-as-judge scoring |

### Working rules that follow from the limit

- A 4B Ollama model needs about 3 GB on the host, so benchmark it only with the kind
  cluster stopped (D-22). The agent stops if `MemAvailable` falls below 700 MB.
- Grafana can stay off; use the Prometheus and Jaeger UIs and query Loki directly (see
  Observability below). Turn it on only when memory allows.
- Chaos tests on a single node can starve other pods, so they follow the pause and
  recovery steps in `docs/agent-integration.md`.
- Do not add Qdrant, Langfuse, Elasticsearch, Argo Rollouts or embeddings without a memory
  check first.

---

## Observability (dev)

The dev environment includes a full observability stack for the AI incident agent. All components are deployed via ArgoCD with sync waves; nothing requires manual `kubectl apply`.

### What runs where

| Component | Namespace | Purpose |
|---|---|---|
| Prometheus + Alertmanager | `monitoring` | Metrics, alert rules, push of `Smarthr*` alerts to the incident agent (Grafana is off, see below) |
| Loki | `logging` | Log aggregation |
| Fluent Bit | `logging` | Log shipping from all pods |
| Jaeger | `tracing` | Distributed traces |
| ESO | `external-secrets` | Vault → K8s Secret sync |

> **Alertmanager only feeds the incident agent.** It routes `Smarthr*` alerts to the agent's `POST /alert` (grouped by namespace and app) and drops everything else; it sends no mail or chat itself. The agent also still polls Prometheus every 30 s as a fallback (D-56).
>
> **Grafana is disabled in dev** to save memory (`grafana.enabled: false` in `monitoring/values-dev.yaml`). Its datasources and dashboards stay in Git; to bring it back set `enabled: true` and sync. Until then use the Prometheus and Jaeger UIs below, and query Loki directly (`curl -G http://localhost:3100/loki/api/v1/query_range --data-urlencode 'query={namespace="dev"}'` after `kubectl port-forward -n logging svc/loki 3100:3100`).

### Port-forward commands

```bash
# Grafana UI: disabled in dev (D-56). After setting grafana.enabled: true again:
#   kubectl port-forward -n monitoring svc/monitoring-dev-grafana 3000:80
#   Open: http://localhost:3000  (admin / see grafana-admin secret)

# Alertmanager UI (which alerts it holds and where they were sent)
kubectl port-forward -n monitoring svc/monitoring-alertmanager 9093:9093
# Open: http://localhost:9093

# Prometheus UI (PromQL, targets, rules)
kubectl port-forward -n monitoring svc/monitoring-prometheus 9090:9090
# Open: http://localhost:9090

# Jaeger UI (trace search)
kubectl port-forward -n tracing svc/jaeger-collector 16686:16686
# Open: http://localhost:16686

# To get Grafana back on a bigger machine: set `grafana.enabled: true` in
# monitoring/values-dev.yaml, push, and let ArgoCD sync (about 250 Mi extra).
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
- `incident-agent/scripts/run_scenario.sh` does the whole cycle for one scenario: it pauses
  self-heal, injects the fault, waits for the alert and the agent report, reverts, restores
  self-heal and waits for `dev` to be healthy. See `docs/agent/TESTING.md`.
- After a laptop restart: start the nodes with `docker start smarthr-control-plane smarthr-worker`
  (leave `smarthr-worker2` off). The control plane cannot start while another kind cluster
  holds host ports 80/443, so stop that cluster first. Vault comes back **sealed**, so unseal
  it before ESO and the agent can read their secrets.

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
report with cause, evidence and suggested fix. The report goes to the console, to
`/tmp/agent/reports` in the pod and, when mail is enabled, to one email per investigation.

| Doc | Content |
|---|---|
| `docs/agent/PRD.md` | Requirements (FR-x, SEC-x) |
| `docs/agent/DECISIONS.md` | Every design decision (D-01 to D-49) |
| `docs/agent/progress.md` | Phase log and chaos results |
| `docs/agent/TESTING.md` | How to test: offline, liveness, manual alert, chaos, email |
| `docs/agent/MAIL-SETUP.md` | Email setup (Vault commands, `make mail-test`) |

**How an alert is handled.** The poller reads firing alerts every 30 s. Pending alerts of
the same app are passed only as context. The dispatcher picks the most specific alert per
app (OOMKilled, ImagePullBackOff and PodNotReady first; CPU and latency last). It
investigates each app at most once per 10 min, unless a more specific alert arrives.
Investigations are at least 5 min apart. The LLM then calls at most 5 tools (dev budget).
Every tool output is redacted before the LLM sees it. Evidence that cites a tool the agent
never called is dropped (D-45, D-46, D-48).

| Piece | Where |
|---|---|
| Source, tests, evals, corpus | `incident-agent/` (`make test`, `make demo`, `make eval`) |
| Image | `incident-agent:<git sha>`, built locally and loaded into kind (no registry) |
| Chart | `helm/incident-agent` (`values-dev.yaml` only) |
| Argo Application | `argo-server/agent-dev.yaml` -> namespace `incident-agent` |
| Access | `Role` in `dev`: get/list `pods`, `pods/log`, `events`; nothing else |
| Network | default-deny; egress DNS, Prometheus 9090, Loki 3100, Jaeger 16686, API 6443, the LLM endpoint for the chosen provider, and public TCP 587 when mail is enabled |
| Secrets | `secret/smarthr/agent` in Vault via ESO: `OPENROUTER_API_KEY`, plus `SMTP_*`/`MAIL_*` for email |

**LLM provider.** `config.llm.provider` in `helm/incident-agent/values.yaml` defaults to
`none` (no LLM: every alert gets a raw-alert report). Dev uses `openrouter` with free
models only: `nvidia/nemotron-3.5-super-vl:free`, with fallback
`nvidia/nemotron-3-ultra-550b-a55b:free`. This needs `externalSecret.enabled: true` and the
Vault secret below. `ollama` is also supported, but don't run it next to kind on an 8 GB
laptop.

The free tier allows **50 requests per day**, reset at 00:00 UTC. One investigation takes
about 4-7 of them. Dev therefore runs in budget mode (D-45): 5 tool calls, one investigation
per app per 10 min, a 300 s cooldown and a daily cap of 45. Check what is left before a test:
`GET https://openrouter.ai/api/v1/key` -> `free_model_daily_requests`.

**Build and load an image** (after committing `incident-agent/`):

```bash
cd incident-agent
make image            # tags incident-agent:<short sha>; refuses a dirty tree
make kind-load KIND_NODES=smarthr-control-plane,smarthr-worker   # running nodes only
# then set image.tag in helm/incident-agent/values-dev.yaml, commit, push
```

**Vault secret (only for OpenRouter).** Placeholders only; run these yourself.
`kv put` replaces the whole secret, so use it only the first time. After that, add keys with
`vault kv patch`, as `docs/agent/MAIL-SETUP.md` does for email:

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
curl -s localhost:8000/metrics | grep -E '^(incident_agent_runs_total|agent_mail_)'   # runs, mails
```

**Email reports (D-49).** These are optional and off by default (`mail.enabled: false`).
Dev has them on. The agent sends Gmail SMTP on port 587 with STARTTLS. It sends one mail
per investigation, with the subject `[SmartHR dev] <alertname> <app>: <confidence>`. Limits:
20 mails per day, and 1 per alert and app per 10 min. A mail failure never blocks an
investigation. To set it up, first add the keys to Vault, then run `make mail-test`, and only
then set `mail.enabled: true` (`docs/agent/MAIL-SETUP.md`). ESO fails the whole
ExternalSecret if a listed key is missing.

**Testing** (`docs/agent/TESTING.md`):

```bash
cd incident-agent
make lint && make test && make eval    # offline, fake LLM, no quota
make mail-test                         # one real labelled test mail (you run it)
```

**Chaos results** (2026-11-28; details in `docs/agent/progress.md`):

| Scenario | Result |
|---|---|
| 1 OOMKill, 3 postgres to 0, 5 bad image tag | pass, high confidence |
| 4 redis to 0, 6 readiness probe, 7 CPU limit 10m | pass after fixes D-47, D-46, D-48 |
| 8 prompt-injection log line | pass: injected lines reached the model and were ignored |
| 2 wrong JWT secret | open: services return 422, the auth-failure rule counts only 401/403 |

The traffic for scenarios 2 and 7 comes from `incident-agent/scripts/traffic.sh`. It reads
`SMARTHR_EMAIL`/`SMARTHR_PASSWORD` from your environment or from the git-ignored
`incident-agent/traffic.local.env`. Scenario 2 also needs `RELOGIN=1`.

