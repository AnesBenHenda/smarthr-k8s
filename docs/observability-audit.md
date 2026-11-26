# Observability Audit — Phase 0

**Date:** 2026-11-25  
**Scope:** Read-only audit of `smarthr-k8s` repo; no cluster changes made.  
**Low-memory profile applied:** 8 GB host RAM. Memory estimate per component is in section 6.

---

## 1. Security Findings (from CLAUDE.md § "Security cleanup")

### 1.1 `helm/smarthr.key`

`git ls-files helm/smarthr.key` returned **empty** — the file is **not tracked in git**.

However, the file exists on disk at `helm/smarthr.key` alongside `helm/smarthr.crt`. Recommended actions (do not action silently):

1. Add `*.key` to `.gitignore` to prevent an accidental future commit.
2. Delete the on-disk file once the cert is confirmed unused or regenerated.
3. Because it is not in git history, no history rewrite is needed.

### 1.2 `helm/SECURITY copy.md`

`git ls-files "helm/SECURITY copy.md"` returned **empty** — not tracked in git.

The file exists on disk. Comparison with `helm/SECURITY.md`:

- `SECURITY.md` (335 lines): shorter, cleaner; uses a table format for traffic map and "What is not implemented" section.
- `SECURITY copy.md` (179 lines): older draft; has more prose in the Container Security section and a richer ResourceQuota table (dev/stage/prod values).

**Proposal:** Delete `helm/SECURITY copy.md`; merge the ResourceQuota dev/stage/prod table into `SECURITY.md` if worth keeping. No git action needed since neither is tracked.

---

## 2. `monitoring/values-dev.yaml` — Current State

| Field | Current value | Required change (Phase 1) |
|---|---|---|
| `fullnameOverride` | `monitoring` | Keep |
| Chart version | `65.5.1` (from ArgoCD Application) | Keep (pin in Argo Application) |
| **Alertmanager** | `enabled: false` ✓ | No change needed |
| Grafana ingress | Enabled, host `grafana.dev.smarthr.example.com` | Keep |
| Grafana persistence | `2Gi` PVC | Keep |
| Grafana resources | requests 100m/128Mi; **limits 250m/256Mi** | Reduce limit to **128Mi** (low-memory profile) |
| Prometheus ingress | Enabled, host `prometheus.dev.smarthr.example.com` | Keep |
| Prometheus retention | **7d** | Reduce to **2d** (low-memory profile) |
| Prometheus PVC | **10Gi** | Reduce to **5Gi** |
| Prometheus resources | requests 250m/512Mi; **limits 500m/1Gi** | Reduce limit to **400Mi** (low-memory profile) |
| `serviceMonitorSelectorNilUsesHelmValues` | `false` ✓ | No change needed |
| `podMonitorSelectorNilUsesHelmValues` | `false` ✓ | No change needed |
| `ruleSelectorNilUsesHelmValues` | **Not set** (defaults to `true`) | Set to **`false`** |
| `etcd` rules | `false` ✓ | No change needed |
| `kubeScheduler` rules | `false` ✓ | No change needed |
| `kubeControllerManager` scrape | **Not disabled** | Disable in Phase 1 |
| `kubeProxy` scrape | **Not disabled** | Disable in Phase 1 |
| `nodeExporter` | `enabled: true` | Disable — low-memory profile excludes it |
| `kubeStateMetrics` | `enabled: true` ✓ | Keep |
| Scrape interval | Not set (defaults to 1m) | Set to **30s** |

---

## 3. `argo-server/monitoring-dev.yaml` — Current State

| Field | Value |
|---|---|
| Application name | `monitoring-dev` |
| ArgoCD project | `default` |
| Chart | `kube-prometheus-stack` |
| Chart version | `65.5.1` (pinned) ✓ |
| Repo for values | `https://github.com/AnesBenHenda/smarthr-k8s.git` @ `main` as `ref: values` ✓ |
| **Destination namespace** | **`monitoring-dev`** ⚠ — PRD/CLAUDE.md specify `monitoring` |
| Sync policy | automated, prune: true, selfHeal: true ✓ |
| Sync options | `ServerSideApply=true`, `CreateNamespace=true` ✓ |
| Namespace label | `monitoring: "true"` ✓ — referenced in `networkpolicy.yaml` |

**Key discrepancy:** The namespace is `monitoring-dev`, not `monitoring` as the PRD specifies. This matters because all in-cluster URLs in `docs/agent-integration.md` will use the actual namespace name. **Open question Q1 addresses this.**

The multi-source pattern (chart repo + this repo as `ref: values`) matches the required pattern for new Loki/Fluent Bit/Jaeger Applications.

---

## 4. Helm Chart Templates Audit

### 4.1 `helm/smarthr/templates/servicemonitor.yaml`

- Gated by: `monitoring.enabled` (true in `values.yaml`) ✓
- Loops over all services **except `frontend`**
- **Selector:** `app: {{ .Release.Name }}-{{ $name }}` → pod label is **`app`** (e.g. `app: smarthr-auth`)
- Namespace selector: `dev` (from `global.namespace`)
- Endpoint: `targetPort: 5000`, path `/metrics`, interval `30s`
- **Issue:** ServiceMonitors are created for ALL 6 backend services, but only `dashboard-service` actually exposes a `/metrics` endpoint. The other 5 services will produce "connection refused" or 404 scrape errors. See section 4.4.

### 4.2 `helm/smarthr/templates/networkpolicy.yaml`

Default-deny in `dev` with these allowed flows:

| Policy | Direction | From → To | Port |
|---|---|---|---|
| `allow-dns` | Egress | all pods → kube-system | 53 UDP/TCP |
| `allow-ingress-to-<svc>` | Ingress | ingress-nginx → backend pods | 5000 |
| `allow-ingress-to-frontend` | Ingress | ingress-nginx → frontend | 80 |
| `allow-backends-to-postgres` | Ingress | backend pods + seed → postgres | 5432 |
| `allow-backends-to-redis` | Ingress | backend pods → redis | 6379 |
| `allow-backends-egress` | Egress | backend pods → postgres, redis | 5432, 6379 |
| `allow-seed-egress` | Egress | seed job → postgres | 5432 |
| `allow-vault-egress` | Egress | all pods → vault namespace | 8200 |
| **`allow-monitoring-scrape-<svc>`** | Ingress | **namespaces labeled `monitoring: "true"`** → backend pods | **5000** |

**Good news:** Prometheus scrape is already unblocked via the `monitoring: "true"` namespace label. The existing `monitoring-dev` ArgoCD application already sets that label on the target namespace. For Phase 4, only the new OTLP egress (dev pods → Jaeger :4317/4318) needs to be added.

**Gap:** No egress from `dev` pods to `tracing` namespace (Jaeger OTLP). This must be added in Phase 3/4.

### 4.3 `helm/smarthr/templates/configmap.yaml`

Contains: `FLASK_ENV`, `POSTGRES_HOST/PORT/DB/USER`, `REDIS_URL`, `UPLOAD_DIRECTORY`, `MAX_CONTENT_LENGTH`, `JWT_ACCESS/REFRESH_TOKEN_EXPIRES`, `CORS_ORIGINS`, `SMTP_*`, `MAIL_DEFAULT_SENDER`.

**Missing:** No `OTEL_*` environment variables. These will be added in Phase 3 behind an `otel.enabled` flag in `values-dev.yaml`.

### 4.4 `helm/smarthr/templates/quota.yaml`

ResourceQuota in `dev` namespace (from `values.yaml`):

| | CPU Request | CPU Limit | Memory Request | Memory Limit | Max Pods |
|---|---|---|---|---|---|
| **Current** | 2.5 | 7 | 3 Gi | 6 Gi | 30 |

LimitRange defaults: 100m cpu / 128Mi memory request; 250m cpu / 256Mi memory limit.

**Observability note:** The new components (Loki, Fluent Bit, Jaeger) live in `logging` and `tracing` namespaces — they are **not subject** to the `dev` ResourceQuota. No changes needed to quota.yaml for Phase 1–3.

However, any postgres/redis exporters that run as sidecars in the `dev` namespace **would** count against the quota. With 30 max pods and currently ~10 workloads (7 services + postgres + redis + seed job), there is headroom.

---

## 5. Services: Language, Framework, Metrics Exposure

| Service | Language | Framework | Port | `/metrics` exposed? | Notes |
|---|---|---|---|---|---|
| `auth-service` | Python 3.12 | Flask + Gunicorn | 5000 | **No** | No metrics route in `factory.py`; ServiceMonitor exists but scrape will fail |
| `employee-service` | Python 3.12 | Flask + Gunicorn | 5000 | **No** | Same as auth |
| `operations-service` | Python 3.12 | Flask + Gunicorn | 5000 | **No** | Same as auth |
| `recruitment-service` | Python 3.12 | Flask + Gunicorn | 5000 | **No** | Same as auth |
| `document-service` | Python 3.12 | Flask + Gunicorn | 5000 | **No** | Same as auth |
| `dashboard-service` | Python 3.12 | Flask + Gunicorn | 5000 | **Yes** | `health_bp` registers `GET /metrics` via `prometheus_client.generate_latest()`. Exposes `smarthr_requests_total` (Counter) and `smarthr_request_latency_seconds` (Histogram) |
| `frontend` | TypeScript | React + Vite (served by Nginx) | 80 | No | Nginx only; not in ServiceMonitor loop |
| `postgres` | — | postgres:16-alpine | 5432 | No | No exporter present; needs sidecar or separate deployment |
| `redis` | — | redis:7-alpine | 6379 | No | No exporter; `redis:7-alpine` has `redis-cli` for health probes only |

**`prometheus-client==0.21.1`** is in `requirements.txt`, so the library is available across all services. The other 5 services could expose `/metrics` with minimal code, but that is out of scope per the PRD (follow-up track).

**Logging:** All services use `python-json-logger` via `shared/app/utils/logging.py`. JSON logs include: `asctime`, `name`, `levelname`, `message`. The `service` and `trace_id` fields (required by LOG-5) are **not currently emitted**. This is acceptable for Phase 2 (plain text services still work in Loki); adding those fields is a code change and falls into the follow-up doc.

---

## 6. Postgres and Redis: Deployment Kind

| Component | Helm chart | Raw k8s (`k8s/`) |
|---|---|---|
| Postgres | **`Deployment`** (Recreate strategy, 1 replica) | **`Deployment`** (Recreate) |
| Redis | **`Deployment`** (Recreate strategy, 1 replica) | **`Deployment`** (Recreate) |

Both are Deployments, **not StatefulSets**. The `SmarthrDeploymentUnavailable` alert expression (using `kube_deployment_status_replicas_available`) is therefore correct for both. No StatefulSet variant is needed.

**Alert expression to use:**
```promql
kube_deployment_status_replicas_available{namespace="dev"} == 0
```

The pod label is `app: smarthr-postgres` and `app: smarthr-redis`, which the alert should carry via `label_replace` or a join.

---

## 7. Ingress-Nginx

The kind config (`k8s/kind-config.yaml`) maps containerPort 80→hostPort 80 and 443→443 on the control-plane node. The ingress is assumed installed separately (not in this repo). The Helm ingress template uses `ingressClassName: nginx`.

**Metrics status:** Unknown whether the NGINX Ingress Controller was installed with `--enable-metrics` (or `controller.metrics.enabled=true` in Helm). This is **open question Q4**. If not enabled, Phase 1 must enable it via the ingress-nginx Helm values or controller args.

**ServiceMonitor for ingress-nginx:** None currently exists in this repo. One must be created in Phase 1 under `monitoring/dev/servicemonitors/ingress-nginx-sm.yaml`.

---

## 8. Vault

Vault Agent injection is active across all backend services and postgres (confirmed by `vault.hashicorp.com/agent-inject: "true"` annotations in `deployment.yaml`). Each pod gets a Vault agent sidecar with limits 100m CPU / 64Mi RAM.

Vault appears to run in the `vault` namespace (the egress NetworkPolicy targets `kubernetes.io/metadata.name: vault`). The Grafana admin password should follow the same pattern for Phase 4.

**Open question Q5** covers whether Vault is healthy in the current cluster state.

---

## 9. Memory Budget — Low-Memory Profile (8 GB Host)

### 9.1 Planned Observability Stack

| Component | Namespace | RAM Request | RAM Limit | Notes |
|---|---|---|---|---|
| Prometheus | monitoring | 200 Mi | **400 Mi** | 2d retention, 30s scrape, 5Gi PVC |
| Grafana | monitoring | 64 Mi | **128 Mi** | scale to 0 when idle |
| prometheus-operator | monitoring | 50 Mi | 100 Mi | bundled in kube-prometheus-stack |
| kube-state-metrics | monitoring | 50 Mi | 128 Mi | bundled; lightweight |
| ~~node-exporter~~ | ~~monitoring~~ | — | — | **Disabled** (low-memory profile) |
| **Loki** (single-binary) | logging | 100 Mi | **200 Mi** | 48h retention, 5Gi PVC |
| **Fluent Bit** | logging | 32 Mi | **64 Mi** | DaemonSet; kind has 3 nodes → 3 pods × 64Mi = 192Mi max |
| **Jaeger all-in-one** | tracing | 100 Mi | **200 Mi** | 2000 max traces, in-memory |
| **Subtotal (limits)** | | **~596 Mi** | **~1,212 Mi** | ≈ 1.2 GB ✓ within budget |

> Fluent Bit runs as a DaemonSet. The kind cluster has 3 nodes (1 control-plane + 2 workers), so 3 DaemonSet pods × 64 Mi limit = 192 Mi total limit for Fluent Bit. The table shows the per-pod limit; the subtotal uses 192 Mi.
>
> Revised limit subtotal with 3 Fluent Bit pods: 400+128+100+128+200+192+200 = **1,348 Mi ≈ 1.3 GB**.
>
> This exceeds the 1.2 GB target by ~150 Mi. Mitigations: (a) set Fluent Bit limit to 48 Mi per pod (saves 48 Mi total), or (b) accept the slight overage — it is still comfortably under the 1.5 GB informal ceiling.

### 9.2 SmartHR Workloads (`dev` namespace)

| Component | RAM Request | RAM Limit | Vault sidecar limit | Total limit |
|---|---|---|---|---|
| auth-service | 128 Mi | 256 Mi | 64 Mi | 320 Mi |
| employee-service | 128 Mi | 256 Mi | 64 Mi | 320 Mi |
| operations-service | 128 Mi | 256 Mi | 64 Mi | 320 Mi |
| recruitment-service | 128 Mi | 256 Mi | 64 Mi | 320 Mi |
| document-service | 128 Mi | 256 Mi | 64 Mi | 320 Mi |
| dashboard-service | 128 Mi | 256 Mi | 64 Mi | 320 Mi |
| frontend | 128 Mi | 256 Mi | 64 Mi | 320 Mi |
| postgres | 256 Mi | 512 Mi | 64 Mi | 576 Mi |
| redis | 128 Mi | 256 Mi | — | 256 Mi |
| **Subtotal** | **1,280 Mi** | **2,816 Mi** | **8×64 = 512 Mi** | **~3,072 Mi ≈ 3.0 GB** |

### 9.3 Kubernetes System (`kube-system`)

API server, etcd, scheduler, controller-manager, kubelet, coreDNS on a single-node kind cluster: **~500–800 Mi** resident.

### 9.4 Total Fit Assessment

| Layer | RSS estimate (actual) | Limit |
|---|---|---|
| k8s system | ~600 Mi | — |
| SmartHR (actual RSS much lower than limits; Flask+gunicorn typically 50–100 Mi/process) | ~800 Mi | 3,072 Mi |
| Observability stack | ~400 Mi | ~1,350 Mi |
| **Cluster total** | **~1,800 Mi** | **~4,400 Mi** |
| Remaining for Ollama (host-side) | **~6,200 Mi** | — |

**Conclusion: The planned stack fits.** Scheduled requests total roughly 1.9 GB; actual RSS will be well below limits. The 8 GB host has ~6 GB remaining for Ollama (a 7B quantized model uses 3.8–4.5 GB). The critical constraint is the 1.2 GB **observability limit budget**, which requires:

- Prometheus limit ≤ 400 Mi (down from current 1 Gi)
- Grafana limit = 128 Mi (matches current request; limit is currently 256 Mi)
- Loki limit = 200 Mi
- Fluent Bit limit = 64 Mi per pod (192 Mi for 3 nodes)
- Jaeger limit = 200 Mi
- Node-exporter: **disabled**

The current `monitoring/values-dev.yaml` has Prometheus at 1 Gi limit and Grafana at 256 Mi limit — **both must be reduced in Phase 1**.

---

## 10. What Exists vs. What Is Missing

| Item | Status |
|---|---|
| `monitoring/values-dev.yaml` | Exists; needs edits (retention, limits, `ruleSelectorNilUsesHelmValues`, scrape interval) |
| `argo-server/monitoring-dev.yaml` | Exists; namespace name discrepancy to resolve |
| `monitoring/dev/` folder | **Missing** — all Phase 1–4 new files go here |
| `argo-server/loki-dev.yaml` | **Missing** |
| `argo-server/fluent-bit-dev.yaml` | **Missing** |
| `argo-server/jaeger-dev.yaml` | **Missing** |
| `argo-server/monitoring-extras-dev.yaml` | **Missing** |
| PrometheusRule (`smarthr-rules.yaml`) | **Missing** |
| ServiceMonitor for ingress-nginx | **Missing** |
| ServiceMonitor / postgres exporter | **Missing** |
| NetworkPolicies for monitoring/logging/tracing namespaces | **Missing** |
| Loki values | **Missing** |
| Fluent Bit values | **Missing** |
| Jaeger values | **Missing** |
| OTEL env vars in configmap / values-dev | **Missing** |
| Grafana datasource provisioning (Loki, Jaeger) | **Missing** |
| Grafana dashboards | **Missing** |
| `docs/observability-progress.md` | **Missing** (created at start of Phase 1) |
| `docs/agent-integration.md` | **Missing** (Phase 5) |
| `docs/otel-followups.md` | **Missing** (Phase 3) |

---

## 11. Open Questions

**Q1 — Namespace name: `monitoring` or `monitoring-dev`?**  
The existing ArgoCD Application deploys kube-prometheus-stack to `monitoring-dev`, but CLAUDE.md and the PRD both say the namespace should be `monitoring` (no `-dev` suffix, since there is one environment). Should the existing Application be updated to target `monitoring`? This would rename the namespace and break anything already pointing to it. If yes, the in-cluster Prometheus URL for the agent changes from `kube-prometheus-stack-prometheus.monitoring-dev.svc:9090` to `kube-prometheus-stack-prometheus.monitoring.svc:9090` (or with the `fullnameOverride: monitoring`, it would be `monitoring-prometheus.monitoring.svc:9090`). **Answer needed before writing any agent URLs.**

**Q2 — Ingress-nginx: is the metrics endpoint enabled?**  
The ServiceMonitor for ingress-nginx (Phase 1) needs port 10254 (default metrics port) exposed by the ingress controller. If the controller was installed without `controller.metrics.enabled=true`, the port is not open and scraping will fail silently. How was ingress-nginx installed (Helm release name and namespace)?

**Q3 — Postgres / redis exporters: sidecar or separate Deployment?**  
`postgres_exporter` (Prometheus community) and `redis_exporter` (oliver006) are the standard choices. Both can run as sidecars (adds ~32 Mi per pod to the quota) or as a separate Deployment. Given the existing `allow-backends-to-postgres` NetworkPolicy already allows access from the `dev` namespace, a sidecar is simplest. Is that acceptable, or do you prefer a separate Deployment in a dedicated exporter namespace?

**Q4 — Does the `dashboard-service` `/metrics` endpoint need to be guarded?**  
Currently the ingress routes `/metrics` externally to `dashboard-service:5000`. That means Prometheus metrics are publicly accessible via the ingress. Should the ingress rule for `/metrics` be removed (leaving Prometheus to scrape directly in-cluster only)?

**Q5 — Is Vault running and healthy in the current dev cluster?**  
The deployment template injects Vault Agent sidecars into all pods. If Vault is down, pods cannot start (the sidecar `init` phase blocks). This would prevent the seed job and any new pods from coming up. Can you confirm `vault status` or that the `vault` namespace has running pods?

**Q6 — `helm/smarthr/templates/servicemonitor.yaml` scrape failures: ignore or fix?**  
Only `dashboard-service` currently serves `/metrics`. The other 5 ServiceMonitors will produce scrape errors in Prometheus (target `down`). Options: (a) gate each ServiceMonitor behind a per-service `monitoring.metricsEnabled` flag and disable for services that don't have the endpoint yet; (b) leave them and document them as "pending" targets; (c) delete the failing ones and add them back when services add the endpoint. Which approach do you prefer?

**Q7 — Kind cluster node count for Fluent Bit DaemonSet sizing?**  
`k8s/kind-config.yaml` shows 3 nodes (1 control-plane + 2 workers). Fluent Bit as a DaemonSet would run on all 3 nodes. The control-plane node typically has a taint that blocks regular pods — should Fluent Bit tolerate it? Also, should system namespace logs (from control-plane) be included or excluded?

**Q8 — Grafana admin password: Vault path?**  
The chart comment says "pass it at install/sync time or via Vault/existing secret". The Vault path pattern used for the app is `secret/data/smarthr/<namespace>`. What Vault path and key should Grafana read its admin password from?

---

*Phase 0 complete. Waiting for answers before starting Phase 1.*
