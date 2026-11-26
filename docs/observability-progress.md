# Observability Progress

## Phase 0: Audit ✓
- [x] `docs/observability-audit.md` written
- [x] Open questions Q1–Q8 answered

## Phase 1: Metrics, ESO, StatefulSets ✓ (pending cluster verification)

### Changed files
| File | Change |
|---|---|
| `monitoring/values-dev.yaml` | Reduced Prometheus limit 1Gi→400Mi, Grafana 256Mi→128Mi; retention 7d→2d, PVC 10Gi→5Gi; scrapeInterval 30s; ruleSelectorNilUsesHelmValues: false; disabled kubeControllerManager/kubeEtcd/kubeScheduler/kubeProxy; disabled nodeExporter; added kube-state-metrics label allowlist for `app` |
| `argo-server/monitoring-dev.yaml` | Destination namespace: `monitoring-dev` → `monitoring` |
| `helm/smarthr/values.yaml` | Added `postgres.kind`, `redis.kind`, `vaultAgent.enabled` flags |
| `helm/smarthr/values-dev.yaml` | Set `postgres.kind: StatefulSet`, `redis.kind: StatefulSet`, `vaultAgent.enabled: false`; removed `/metrics` from ingress.apiPaths |
| `helm/smarthr/templates/deployment.yaml` | Conditional StatefulSet for postgres/redis; conditional ESO vs Vault Agent for all pods |
| `helm/smarthr/templates/service.yaml` | Added headless services for postgres/redis when `kind: StatefulSet` |
| `helm/smarthr/templates/postgres-pvc.yaml` | Skipped when `postgres.kind: StatefulSet` |

### New files
| File | Purpose |
|---|---|
| `monitoring/dev/rules/smarthr-rules.yaml` | PrometheusRule: 8 alerts (pods, deployments/statefulsets, ingress) |
| `monitoring/dev/servicemonitors/ingress-nginx-sm.yaml` | ServiceMonitor for ingress-nginx controller |
| `monitoring/dev/servicemonitors/postgres-exporter-sm.yaml` | ServiceMonitor for postgres_exporter |
| `monitoring/dev/servicemonitors/redis-exporter-sm.yaml` | ServiceMonitor for redis_exporter |
| `monitoring/dev/exporters/postgres-exporter.yaml` | postgres_exporter Deployment + Service + NetworkPolicies |
| `monitoring/dev/exporters/redis-exporter.yaml` | redis_exporter Deployment + Service + NetworkPolicies |
| `monitoring/dev/eso/secretstore.yaml` | ESO SecretStore pointing to Vault (TODO: verify path/role) |
| `monitoring/dev/eso/externalsecret.yaml` | ESO ExternalSecret syncing Vault secrets → `smarthr-vault-secrets` |
| `argo-server/eso-dev.yaml` | ArgoCD Application for ESO operator (wave -1) |
| `argo-server/monitoring-extras-dev.yaml` | ArgoCD Application for plain manifests in monitoring/dev/ (wave 2) |

### TODO(verify) items from Phase 1
- `kube-state-metrics` flag `--metric-labels-allowlist=pods=[app,...]`: confirm flag syntax for the version bundled in chart 65.5.1
- `kube_pod_labels` carries `label_app`: verify after Prometheus scrapes kube-state-metrics
- cAdvisor join with `kube_pod_labels` for `SmarthrCPUThrottling`: may need adjustment
- ingress-nginx ServiceMonitor port name: run `kubectl get svc -n ingress-nginx -o yaml` to confirm
- ingress-nginx metric label names: verify `namespace="dev"` filter and `service` label format
- `SmarthrHighLatency` threshold: 2.0 s is a placeholder; tune after baseline
- `kube_statefulset_status_replicas_ready`: confirm metric name for kube-state-metrics in this chart version
- ESO SecretStore: Vault server URL, kubernetes auth mount path, role name (`smarthr-dev`)
- ESO ExternalSecret: Vault path `smarthr/dev` and property names (`POSTGRES_PASSWORD`, `JWT_SECRET_KEY`, `SECRET_KEY`)
- postgres-exporter image version: `v0.15.0` — confirm latest stable
- redis-exporter image version: `v1.62.0` — confirm latest stable
- ESO chart version: `0.10.7` — confirm latest stable

## Phase 2: Logs (Loki + Fluent Bit) ✓ (pending cluster verification)

### New files
| File | Purpose |
|---|---|
| `monitoring/loki-values-dev.yaml` | Loki 3.6.20 (chart 7.7.0): SingleBinary, filesystem, 48h retention, 5Gi PVC, 200Mi limit, auth disabled, caches/gateway/canary/test off |
| `monitoring/fluent-bit-values-dev.yaml` | Fluent Bit 5.1.3 (chart 0.58.3): DaemonSet; tail → Kubernetes filter → exclude kube-system/monitoring/logging/tracing → Loki output; 64Mi limit; control-plane + master tolerations |
| `argo-server/loki-dev.yaml` | ArgoCD Application for Loki (wave 1, namespace logging) |
| `argo-server/fluent-bit-dev.yaml` | ArgoCD Application for Fluent Bit (wave 2, namespace logging) |

### Design decisions
- `fullnameOverride: loki` → Loki Service is named `loki` in namespace `logging`; Fluent Bit reaches it at `loki.logging.svc:3100`
- Fluent Bit labels on Loki streams: `namespace`, `app` (from pod label), `pod`, `container` — no auto-kubernetes labels
- `Auto_Kubernetes_Labels Off` + `Remove_Keys kubernetes,stream` keeps log body clean
- Fluent Bit in `logging` namespace alongside Loki; no additional NetworkPolicy needed (no deny-all in that namespace)

### TODO(verify) items from Phase 2
- Loki `loki-sc-rules` sidecar (sideloader for rule files) has no resource limits — monitor memory on first deploy
- Fluent Bit label `app=$kubernetes['labels']['app']` will be empty string for pods without an `app` label (non-smarthr system pods pass through to other namespaces; smarthr pods always have it)
- Loki chart version `7.7.0` — confirm this remains latest stable before deploy
- Fluent Bit chart version `0.58.3` — confirm latest stable before deploy
- NetworkPolicies for `logging` namespace (Fluent Bit → Loki, Prometheus → Loki metrics scrape): deferred to Phase 4

## Phase 3: Traces (Jaeger + OTLP) ✓ (pending cluster verification)

### New files
| File | Purpose |
|---|---|
| `monitoring/jaeger-values-dev.yaml` | Jaeger 2.23.0 (chart 4.20.0): all-in-one, in-memory 2000 traces, OTLP gRPC 4317 / HTTP 4318, 200Mi limit |
| `argo-server/jaeger-dev.yaml` | ArgoCD Application for Jaeger (wave 1, namespace tracing) |
| `docs/otel-followups.md` | Per-service SDK changes required in the app repo to emit traces |

### Changed files
| File | Change |
|---|---|
| `helm/smarthr/values.yaml` | Added `otel` block: `enabled: false`, `services: []` (stage/prod unchanged) |
| `helm/smarthr/values-dev.yaml` | Added `otel.enabled: true`, endpoint, sampler, `services: [auth, employee, operations]` |
| `helm/smarthr/templates/configmap.yaml` | Added `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` when `otel.enabled` |
| `helm/smarthr/templates/deployment.yaml` | Added `env: [{OTEL_SERVICE_NAME: <name>}]` for services in `otel.services` list |

### Design decisions
- `fullnameOverride: jaeger-collector` → Service is `jaeger-collector.tracing.svc`, matching CLAUDE.md OTLP URL
- `userconfig` YAML provides the full Jaeger 2.x/OTEL pipeline config: memory backend → 2000 trace cap, OTLP receiver on both ports
- Shared ConfigMap carries the 3 endpoint/sampler vars (harmless on non-instrumented services); `OTEL_SERVICE_NAME` is a pod-level `env` entry only on the 3 enabled services
- Stage/prod render hash unchanged: `0a18fed04fc29f03a1530cdb994593b4` before = after

### TODO(verify) items from Phase 3
- Jaeger chart 4.20.0 is marked "Experimental — no stability guarantees"; confirm it works before deploy
- `healthcheckv2.use_v2: true` required in Jaeger 2.23.0 — verify exact extension name has not changed
- OTEL SDK not yet installed in app containers; traces won't flow until `docs/otel-followups.md` changes are applied to the app repo

## Phase 4: Grafana datasources, dashboards, NetworkPolicies ✓ (pending cluster verification)

### Changed files
| File | Change |
|---|---|
| `monitoring/values-dev.yaml` | Added `grafana.additionalDataSources` (Loki uid=loki, Jaeger uid=jaeger); `grafana.sidecar.dashboards` (enabled, label `grafana_dashboard: "1"`, searchNamespace: monitoring); admin password comment + existingSecret TODO |
| `helm/smarthr/templates/networkpolicy.yaml` | Added `allow-otlp-egress` rule (backend → tracing:4317/4318), gated by `otel.enabled` |
| `README.md` | Updated repo structure tree; added Observability section (components, port-forward commands, example PromQL/LogQL) |
| `helm/SECURITY.md` | Added Observability Extensions section: NP table, OTLP egress, Fluent Bit host access exceptions, Grafana admin credential guidance |

### New files
| File | Purpose |
|---|---|
| `monitoring/dev/dashboards/smarthr-overview.yaml` | Grafana dashboard ConfigMap: 8 panels (pod ready/not-ready/restarts/p95 stats + CPU/memory/5xx/latency timeseries) |
| `monitoring/dev/dashboards/smarthr-logs-traces.yaml` | Grafana dashboard ConfigMap: logs panel (Loki) + explore shortcuts markdown |
| `monitoring/dev/networkpolicies/monitoring-netpols.yaml` | 9 NetworkPolicies: default-deny, DNS, ingress-nginx→Grafana/Prometheus, Prometheus scrape dev+ingress, Grafana datasource egress, kube-state-metrics, Grafana sidecar k8s-api; incident-agent placeholder commented |
| `monitoring/dev/networkpolicies/logging-netpols.yaml` | 6 NetworkPolicies: default-deny, DNS, Fluent Bit→Loki, Fluent Bit→k8s API, Loki ingress, Loki memberlist; incident-agent placeholder commented |
| `monitoring/dev/networkpolicies/tracing-netpols.yaml` | 4 NetworkPolicies: default-deny, DNS, Jaeger OTLP ingress (dev:4317/4318), Jaeger query ingress (monitoring:16686); incident-agent placeholder commented |

### Quota check (dev namespace)
- 9 chart workloads + 2 exporters = 11 pods (quota: 30) ✓
- Memory limits: ~2.56 GiB (quota: 6 GiB) ✓
- NetworkPolicies do not count toward resource quotas ✓

### Stage/prod render hash
Unchanged: `0a18fed04fc29f03a1530cdb994593b4` before = after all Phase 4 edits ✓

### TODO(verify) items from Phase 4
- Grafana datasource UIDs: `prometheus`, `loki`, `jaeger` — verify after first sync that Grafana assigns these exact UIDs; adjust derived-field `datasourceUid` in Loki config if Jaeger gets a different UID
- Dashboard PromQL uses `exported_namespace="dev"` for ingress-nginx metrics — verify label name after `kubectl get --raw /metrics` on the ingress-nginx pod
- `monitoring-prometheus-scrape-ingress` port 10254 — verify ingress-nginx metrics port with `kubectl get svc -n ingress-nginx -o yaml`
- Grafana admin: `grafana-admin` Secret in `monitoring` namespace must be created (via ESO ExternalSecret) before Grafana will start
- Loki sidecar `app.kubernetes.io/name: loki` label selector in NetworkPolicy — verify label matches what chart 7.7.0 sets on the StatefulSet

## Phase 5: Agent handover contract — pending

## Closing pass

### Item 1: JWT secret wiring (dev): no mismatch, no change
- Suspected: dev pods receive `JWT_SECRET_KEY` while `backend/shared/app/config.py` reads `JWT_SECRET`.
- Result: **false alarm.** `monitoring/dev/eso/externalsecret.yaml` has a `target.template` that maps the Vault property `JWT_SECRET_KEY` to the Secret key `JWT_SECRET`. With ESO 0.10.7 (template engine v2, default `mergePolicy: Replace`) the Secret `smarthr-vault-secrets` holds only `DATABASE_URL`, `JWT_SECRET`, `SECRET_KEY` and `POSTGRES_PASSWORD`. All 7 dev Deployments load it via `envFrom` (checked in the dev render).
- Stage/prod: Vault Agent templates in `deployment.yaml` export `JWT_SECRET`, so there is no mismatch there either.
- TODO(verify) after sync: `kubectl get secret smarthr-vault-secrets -n dev -o jsonpath='{.data}' | jq 'keys'` (prints key names only) includes `JWT_SECRET`.

### Found, not fixed
- `helm/smarthr/templates/seed-job.yaml`: the `smarthr-db-seed` post-install Job always uses Vault Agent injection (not gated by `vaultAgent.enabled`). In dev, where ESO replaces Vault Agent, the Job still needs the Vault injector and the `smarthr-dev` Vault role, and its sidecar requests add to the quota. The template is shared with stage/prod, so I left it as is. A gated `envFrom: smarthr-vault-secrets` branch would fix it.

### Items 2 and B: kind config, git hygiene, Argo branch
- `k8s/kind-config.yaml`: single control-plane node, `name: smarthr-dev` (context `kind-smarthr-dev`). Kept `extraPortMappings` 80/443 and the `ingress-ready=true` node label.
- `.gitignore`: it was deleted only in the working tree (no commit removed it), so this looked accidental. Restored it and added `*.local.env`. `*.key` was already there.
- Stage/prod chart renders compared with `main`: **byte-identical** after restoring YAML comments that an earlier phase removed from `deployment.yaml`. New baseline `md5sum` of `helm template smarthr helm/smarthr -f values.yaml -f values-<env>.yaml -n <env>`: stage `84121ce6e9b8afe6aaa9b5c31c83bf59`, prod `59935dda68c3396289c8bba8710f490d`. The `0a18fed…` hash recorded in earlier phases came from a different command and is not reproducible.

### TODO: revert to main before merge
These dev Application sources point at `feat/dev-observability` so ArgoCD deploys the branch:
- `argo-server/dev-application.yaml`: `spec.source.targetRevision`
- `argo-server/monitoring-dev.yaml`: `ref: values` source
- `argo-server/loki-dev.yaml`: `ref: values` source
- `argo-server/fluent-bit-dev.yaml`: `ref: values` source
- `argo-server/jaeger-dev.yaml`: `ref: values` source
- `argo-server/monitoring-extras-dev.yaml`: `monitoring/dev` path source

Each line carries `# TODO: revert to main before merge`. Stage/prod Applications are untouched.

## Live verification on kind (2026-11-26)

Cluster: the existing `kind-smarthr` cluster (the user's choice), reduced from 3 to
2 nodes for memory. `smarthr-worker2` was drained, its container stopped and its
Node object removed. It is not deleted: `docker start smarthr-worker2` brings it
back, together with the old `monitoring-dev` Prometheus volume stored on it.
The committed `k8s/kind-config.yaml` describes the target single-node cluster.

### Memory after each step (host MemAvailable; stop rule < 700 MB)

| Step | Nodes (docker stats) | MemAvailable |
|---|---|---|
| Start (ArgoCD, Vault, ingress-nginx, metrics-server, 3 nodes) | 1.19 GiB + 436 MiB + 305 MiB | 1291 MB |
| ESO | 1.38 GiB + 461 MiB + 535 MiB | 1323 MB |
| smarthr-dev applied (pods waiting on Secret) | 1.29 GiB + 365 MiB + 547 MiB | 727 MB → 583 MB, swap full: **stopped**, user closed Firefox |
| worker2 removed | 1.54 GiB + 1.20 GiB | 2222 MB |
| monitoring (Prometheus, Grafana, KSM, operator) | | 1960 MB |
| extras (rules, ESO objects, exporters, netpols) + SmartHR pods running | | 1267 MB |
| pass 2: Grafana scaled to 0 | | 1476 MB |
| Loki | | 1623 MB |
| Fluent Bit (2 pods) | | 1289 MB |
| Jaeger | 1.49 GiB + 2.33 GiB | 1233 MB |

Actual usage per namespace with everything up except Grafana (`kubectl top`):
dev 748Mi · monitoring 367Mi · logging 148Mi · tracing ~11Mi (empty store) ·
argocd 439Mi · ingress-nginx 218Mi · external-secrets 82Mi · vault 64Mi.
Observability total ≈ 526Mi (≈ 790Mi with Grafana), within the 1.2 GB budget.

### Verified live
- All dev Applications Synced/Healthy: eso-dev, smarthr-dev, monitoring-dev, monitoring-extras-dev, loki-dev, fluent-bit-dev, jaeger-dev
- ESO → Vault works; Secret `smarthr-vault-secrets` keys: `DATABASE_URL, JWT_SECRET, POSTGRES_PASSWORD, SECRET_KEY` (item 1 confirmed live)
- `smarthr-db-seed` Job completed (Vault Agent injection works in dev)
- Prometheus: 18/18 targets up; 10 SmartHR rules loaded, health ok; `promtool check rules` SUCCESS
- `SmarthrImagePullBackOff` fired with the full label contract (standalone pod `app=smarthr-chaos-test`, deleted afterwards)
- LogQL `{namespace="dev", app="smarthr-auth"}` returns lines
- Jaeger pipeline: telemetrygen → OTLP/HTTP `jaeger-collector.tracing.svc:4318` → 5 traces via `/api/v3/traces` (test pod deleted)

### Fixed during the live run (all committed on feat/dev-observability)
- `dev-application.yaml`: `helm.releaseName: smarthr` (Argo defaulted to `smarthr-dev`, so every name was `smarthr-dev-*`)
- `eso-dev.yaml`: cert-controller limit 32Mi → 128Mi (OOMKilled)
- `monitoring/dev/namespaces/`: create `logging`/`tracing` before extras NetworkPolicies (sync failed)
- ServiceMonitors only for services that serve `/metrics` (`services.<name>.metrics: false`; 5 targets returned 404)
- ingress-nginx: metrics Service on 10254; `honorLabels: true`, otherwise `namespace`/`service` become `exported_*` and the ingress rules never match
- Prometheus egress to CoreDNS 9153
- `SmarthrPodNotReady` ignores `Succeeded` pods (fired for the completed seed Job)
- Exporter CPU limits raised (`SmarthrCPUThrottling` fired at 57–58 %)
- Loki 3.6: `compactor.delete_request_store: filesystem` (CrashLoopBackOff without it)
- Jaeger 2.23: `healthcheckv2.http.endpoint` (CrashLoopBackOff without it)
- NetworkPolicies: Jaeger pod label is `jaeger`, not `jaeger-collector`; API server egress via `ipBlock 172.19.0.0/16:6443` (Fluent Bit and Grafana sidecar could not reach the API)

### Live changes outside Git (not GitOps; documented)
- ingress-nginx controller: `--enable-metrics=true` (off by default in v1.15; README install step updated)
- `monitoring-dev` Application: `selfHeal: false` and Grafana scaled to 0. Restore with `kubectl apply -n argocd -f argo-server/monitoring-dev.yaml`
- `smarthr-dev`: one stuck sync terminated and a sync of `uploads-pvc` only (after the empty PVCs on worker2 were recreated)

### Found, not fixed
- Auth service logs the attempted `email` on failed logins, so personal data ends up in Loki. Redact in the agent, or mask in Fluent Bit later.
- Jaeger 2.23 has no legacy `/api/*` query endpoints (404); Grafana's Jaeger datasource may not work. Unchecked because Grafana was scaled to 0.
- The `smarthr-db-seed` Job pod has no `app` label, so alerts about it carry `app=""`.
- kube-prometheus-stack default rules fire alongside the SmartHR rules (`Watchdog`, `InfoInhibitor`, `PrometheusNotConnectedToAlertmanagers`, `CPUThrottlingHigh`, …). The agent filters on the `Smarthr` prefix; disabling the default rules would also save Prometheus memory.
- `seed-job.yaml` always uses Vault Agent (see item 1 above).

### Remaining TODO(verify)
- Ingress alerts (`SmarthrHighErrorRate`, `SmarthrHighAuthFailureRate`, `SmarthrHighLatency`) and the OOM/restart/unavailable alerts have not fired yet. Run chaos scenarios 1–4 and 7.
- Grafana datasource UIDs and the Loki → Jaeger derived field; Grafana Jaeger datasource against the v3 API
- Jaeger gRPC query port 16685 not queried
- Ollama at `172.19.0.1:11434` from a pod (needs `OLLAMA_HOST=0.0.0.0:11434`)
- Item 5 (memory table from `helm template` requests/limits in `docs/observability-audit.md`) is still open; the live usage above is measured, not rendered
