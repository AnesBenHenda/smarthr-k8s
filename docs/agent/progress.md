# Incident agent: progress

Branch `feat/incident-agent` (from `feat/dev-observability` @ 7cc846f). Phases from CLAUDE.md "Incident agent".

## Phase 0: PRD, decisions, endpoint check (2026-11-26)

- [x] Branch created
- [x] `docs/agent/PRD.md` (SmartHR adaptation)
- [x] `docs/agent/DECISIONS.md` (D-01..D-20, Q-01..Q-06)
- [x] Read-only endpoint check on `kind-smarthr` (port-forward + GET only)
- [x] Open questions answered (D-21..D-25); Q-06 keeps its default
- ruff + pytest: n/a (no Python code yet)

### Endpoint check (GET only, via port-forward)

| Check | Result |
|---|---|
| Services `monitoring-prometheus`, `loki`, `jaeger-collector` | ✅ exist, ports 9090 / 3100 / 16686+16685 |
| Prometheus `/api/v1/alerts` | ✅ 200; 9 alerts, none `Smarthr*` firing (cluster healthy) |
| Prometheus `/api/v1/rules` | ✅ all 10 `Smarthr*` rules loaded |
| PromQL `/api/v1/query` | ✅ |
| Loki `/loki/api/v1/labels` | ✅ `app, container, job, namespace, pod, service_name` |
| Loki `app` values | ⚠️ only `smarthr-auth`, `smarthr-postgres` |
| LogQL `{namespace="dev", app="smarthr-auth"}`, last 1 h | ⚠️ 0 lines (idle); label exists |
| Jaeger `/api/v3/services` | ✅ 200: `jaeger`, `smarthr-otel-test` |
| Jaeger legacy `/api/services` | 404, as documented |
| Ollama on host `:11434/api/tags` | ✅ listening on `*:11434`; models `qwen3-vl:4b`, `nomic-embed-text` |
| Namespace `incident-agent` | not present (expected before Phase 4) |
| dev pods | 11 Running + seed Job Succeeded; `app` labels match agent-integration.md |

MemAvailable: 706 MB before the check, 771 MB after.

### TODO(verify)
- Ollama reachable from a pod at the kind gateway `:11434` (Phase 4)
- Kubernetes API egress CIDR/port for the `incident-agent` NetworkPolicy on `kind-smarthr`
- Whether `kubectl port-forward` traffic to the agent is subject to its NetworkPolicy on kindnet
- Vault path for the agent secret (Q-05)
