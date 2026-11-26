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

## Phase 1: core agent (2026-11-26)

- [x] `incident-agent/` project: Python 3.12 via uv, exact pins in `pyproject.toml` + `uv.lock`
- [x] Settings in YAML (`config/local.yaml` host + port-forwards, `config/dev.yaml` in-cluster for Phase 4); secrets only from env / `agent.local.env` (git-ignored)
- [x] Read-only by construction: every cluster client goes through `agent/readonly.py` (transport rejects non-GET); only `llm.py` may POST, and only to the LLM
- [x] Tools: `query_prometheus`, `get_pod_status`, `get_pod_events`, `get_logs` (LogQL built by the tool, allow-list D-24), `get_trace` (Jaeger `/api/v3`; empty = UNKNOWN). Namespace pinned to `dev`, names validated, 10 s timeout, line/byte caps, redaction on every result
- [x] `llm.py`: Ollama (`keep_alive: 0`, `think: false`), OpenRouter (`:free` enforced by config validation, fallback `models` list), FakeLLM, daily cap wrapper
- [x] LangGraph loop (`agent/graph.py`): 8 tool calls, then one final request without tools; tool output wrapped as untrusted
- [x] Investigator: 120 s timeout, raw-alert report when the LLM is down or capped (FR-15), evidence citing uncalled tools is dropped, no evidence = `insufficient_evidence`
- [x] Intake: poller (firing `Smarthr*` in `dev`), `POST /alert` (single alert or `{"alerts": [...]}`), dedup 10 min, 2 workers, bounded queue (overflow counted)
- [x] Sinks (`Sink`: console, file .md + .json), tracer (`Tracer`: JSONL per incident), `/metrics` (`incident_agent_*`), `/healthz`
- [x] `make demo`: scenario 1 offline (fixtures + scripted fake LLM) → report, dedup on 2nd poll, 5 cluster requests, all GET

### Checks
| Check | Result |
|---|---|
| `uv run ruff check .` / `ruff format --check .` | ✅ clean |
| `uv run pytest -q` | ✅ 89 passed (fake LLM, no network, no cluster) |
| `make demo` | ✅ exit 0, methods `['GET']` |
| Peak RSS of the demo run (FastAPI + LangGraph loaded) | 78 MiB (pod limit 256Mi) |
| MemAvailable before / after | 1563 MB / 1735 MB |

No live cluster access in Phase 1 (one read-only `kubectl get pod` to copy the real container/image name into the fixture).

### TODO(verify)
- Jaeger `/api/v3` OTLP JSON field names on a real SmartHR span (`tools._otlp_spans`)
- `think: false` and tool-calling behaviour of `qwen3:4b` (Phase 2 benchmark, cluster stopped)
- Ollama reachable from a pod at `172.19.0.1:11434` (`config/dev.yaml`, Phase 4)

### Found, not fixed
- Dev pods run `anesbhd/smarthr-*:latest` images, against the "never latest" convention.
