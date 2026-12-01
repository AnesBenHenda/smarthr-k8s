# PRD: AI Incident Triage Agent for SmartHR dev

| | |
|---|---|
| **Status** | v0.3, adapted from `PRD-incident-agent.md` v0.2 (Medicare) |
| **Scope** | `dev` only, kind cluster `kind-smarthr`, repo `smarthr-k8s` |
| **Sources** | `docs/agent-integration.md` wins on cluster facts. `PRD-observability-for-incident-agent.md` Appendix A wins on scope. Everything else follows the original PRD. Rationale for each change: `DECISIONS.md` |

## 1. Overview

When a SmartHR alert fires, the agent investigates the cluster with read-only tools,
searches past postmortems and writes a short report: probable cause, evidence,
confidence and suggested fix. It uses free LLMs only (Ollama on the host or
OpenRouter `:free`). Prompts, model and retrieval settings live in Git and are gated by
an offline evaluation before they change.

## 2. Goals

| ID | Goal | Measured by |
|---|---|---|
| G1 | First report within 90 s of the alert entering `firing` (poll interval included) | run duration metric, chaos tests |
| G2 | Every claim backed by tool output | faithfulness score >= 90 % |
| G3 | Cannot modify the cluster | GET-only clients, get/list RBAC, a test that fails on any write call |
| G4 | Prompt/model/retrieval changes blocked if quality drops | eval gate (accuracy >= 80 %, faithfulness >= 90 %) |
| G5 | Fits repo conventions: Helm, ArgoCD, Vault + ESO, NetworkPolicy, non-root | Phase 4 review |
| G6 | Free models only, switched by one value (`llm.provider`) | `llm.py` factory |

## 3. Non-goals

Auto-remediation; hosting an LLM in the cluster; paid LLM APIs; staging/prod;
Alertmanager; canary rollouts (Argo Rollouts); Qdrant, embeddings, Langfuse or any other
extra in-cluster service; predictive alerts (original PRD phase 4, out of scope here).

## 4. Architecture (dev)

```
 monitoring                                   incident-agent (ns)
 Prometheus ◄── GET /api/v1/alerts (30 s) ──┐ ┌───────────────────────────────────┐
     ▲                                       └─┤ agent pod: FastAPI + poller +     │
     │ PromQL (GET)                            │ LangGraph, read-only tools:       │
     └─────────────────────────────────────────┤  query_prometheus                 │
 logging   Loki   ◄── LogQL (GET) ─────────────┤  get_pod_status / get_pod_events  │
 tracing   Jaeger ◄── /api/v3 (GET) ───────────┤  get_logs / get_trace             │
 dev       K8s API ◄── get/list (Role in dev) ─┤  search_postmortems (BM25, local) │
                                               │ POST /alert (manual, demos)       │
                                               └──────────────┬────────────────────┘
                                         redacted text only   ▼
                                     LLM: Ollama (host :11434) | OpenRouter :free
                                                      │
                                    report → console + file sink, JSONL trace
```

All tool execution happens in the agent process. Clients and RBAC are the safety
boundary, not the prompt.

## 5. Functional requirements

### 5.1 Alert intake
- **FR-1** Poll `GET http://monitoring-prometheus.monitoring.svc:9090/api/v1/alerts`
  every 30 s and take `state == "firing"` alerts whose `alertname` starts with `Smarthr`.
  Built-in kube-prometheus-stack alerts are ignored.
- **FR-2** Keep `POST /alert` for demos and chaos tests. It accepts the same alert shape as
  `/api/v1/alerts` (labels, annotations, activeAt), answers 202 at once and runs in the background.
- **FR-3** Dedup on `alertname + namespace + (pod or app)` for 10 min. Deployment and
  StatefulSet alerts have no `pod` label. When `app` is empty, fall back to
  `deployment`/`statefulset`/`service` as in agent-integration.md §3.
- **FR-4** At most 2 concurrent runs; extra alerts queue (bounded) and the overflow is
  logged and counted, never silently dropped. Daily LLM request cap is configurable.

### 5.2 Tools (all read-only)

| Tool | Backend | Notes |
|---|---|---|
| `query_prometheus` | Prometheus `GET /api/v1/query`, `/query_range` | instant/range PromQL |
| `get_pod_status` | K8s API get/list pods in `dev` | phase, restarts, last termination reason |
| `get_pod_events` | K8s API list events in `dev` | probe, pull, kill, scheduling events |
| `get_logs` | Loki `GET /loki/api/v1/query_range` | labels `namespace, app, pod, container`; field `levelname` |
| `get_trace` | Jaeger `GET /api/v3/services`, `/api/v3/traces` | services are not instrumented yet: an empty result is reported as **unknown**, never as evidence |
| `search_postmortems` | BM25 over `incident-agent/corpus/*.md` | behind a `Retriever` interface |

- **FR-5** Namespace must be exactly `dev`. Log queries only for apps on the config
  allow-list; document, employee and recruitment are excluded by default (D-24).
- **FR-6** Each tool has a timeout and an output cap (lines and bytes), truncating with a marker.
- **FR-7** Max 8 tool calls and 120 s per run.
- **FR-8** Every tool result is redacted before it reaches the LLM: emails, JWTs/bearer
  tokens, API keys, DB URLs/connection strings, UUIDs and numeric ids. Missing data is
  stated as missing.

### 5.3 Report
- **FR-9** Summary, probable cause, confidence (high/medium/low), evidence list (tool +
  finding), suggested fix, cited postmortems.
- **FR-10** Insufficient evidence produces an explicit "insufficient evidence" report.
- **FR-11** Sinks behind a `Sink` interface: console and a file per incident (D-21).

### 5.4 Retrieval
- **FR-12** 12-15 Markdown postmortems with sections Symptoms, Cause and Fix, chunked per
  section with the title kept in each chunk. The BM25 index is built in process at startup
  from the corpus, and its version is the corpus content hash.
- **FR-13** A score threshold drops weak matches. Qdrant replaces BM25 only if retrieval
  tests fail **and** you approve after a memory check.

### 5.5 LLM provider
- **FR-14** `llm.py` factory: `ollama` | `openrouter`, selected by `llm.provider`. Ollama
  is reached at the kind gateway on port 11434 (TODO(verify) from a pod). OpenRouter uses
  `:free` models only and a fallback list.
- **FR-15** If the LLM is unavailable or over the cap, write the raw alert plus a note.
- **FR-16** A model becomes default only after the Phase 2 benchmark.
- **FR-17** Tests use a fake LLM. No test needs a network or a cluster.

### 5.6 Configuration as code
Model, prompts, limits, allow-lists, poll interval and retrieval settings live in a config
file (Phase 1) and later in Helm values/ConfigMap (Phase 4). Nothing is hardcoded.

## 6. Agent observability
- **Tracer interface** → local JSONL, one file per incident: tool calls, arguments,
  output sizes, tokens, latency, final report. No Langfuse.
- **Prometheus metrics** on `/metrics`: alerts seen, runs started/failed/deduped,
  tool errors, run duration, LLM requests and tokens. ServiceMonitor in Phase 4.

## 7. Security
| ID | Requirement (SmartHR) |
|---|---|
| SEC-1 | No secrets in Git, logs or output. Keys from env or git-ignored `*.local.env`; in cluster from Vault via ESO, like the existing dev chart. Ollama needs no key |
| SEC-2 | Only if OpenRouter is used: Vault path `secret/smarthr/agent`, policy `smarthr-agent-dev`, Kubernetes-auth role bound to SA `incident-agent` (D-25) |
| SEC-3 | One `Role` in `dev`: get/list on `pods`, `pods/log`, `events`. No ClusterRole, no secrets, no write verbs |
| SEC-4 | Redaction (FR-8), tested with fixtures |
| SEC-5 | Log allow-list in config; `smarthr-document`, `smarthr-employee`, `smarthr-recruitment` excluded by default; `smarthr-auth` allowed with redaction (D-24) |
| SEC-6 | Tool output is untrusted data; injection suite in Phase 2 |
| SEC-7 | uid 1000, read-only root filesystem, writable `emptyDir` for `/tmp` and traces |
| SEC-8 | Default-deny NetworkPolicy. Egress: DNS, K8s API, Prometheus 9090, Loki 3100, Jaeger 16686, Ollama host 11434 or HTTPS 443 for OpenRouter. Ingress: none needed for polling; `POST /alert` used via port-forward |
| SEC-9 | Pod limit 256Mi; requests/limits fit the dev quota |

## 8. Phases (CLAUDE.md numbering)

| Phase | Deliverable | Gate |
|---|---|---|
| 0 | This PRD, `DECISIONS.md`, read-only endpoint check | your review |
| 1 | FastAPI, poller, LangGraph, tools, `llm.py`, redaction, console/file sink, fake-LLM tests, `make demo` | ruff + pytest |
| 2 | Golden incidents (scenarios 1-7), scorer, injection suite, gate, model benchmark | accuracy >= 80 %, faithfulness >= 90 % |
| 3 | BM25 over 12-15 postmortems, `search_postmortems`, retrieval tests | retrieval tests |
| 4 | Dockerfile, kind load, Helm chart, Argo app, Role, NetworkPolicy, ESO secret | **your approval** |
| 5 | Chaos scenarios 1-8 with the self-heal pause | **your approval** |

## 9. Acceptance scenarios (agent-integration.md §6)

| # | Fault | Alert the agent receives | Expected diagnosis |
|---|---|---|---|
| 1 | employee memory limit too low | `SmarthrPodOOMKilled` / `SmarthrPodRestartingTooOften` | OOMKilled, raise limit |
| 2 | auth wrong `JWT_SECRET` | `SmarthrHighInvalidTokenRate` (was `SmarthrHighAuthFailureRate`; the services answer 422, see D-54) | 422 spike, secret mismatch |
| 3 | postgres StatefulSet scaled to 0 | `SmarthrStatefulSetUnavailable` (+ 5xx) | DB down, services fail to connect |
| 4 | redis StatefulSet scaled to 0 | `SmarthrStatefulSetUnavailable` | cache connection errors |
| 5 | bad image tag on recruitment | `SmarthrImagePullBackOff` | ImagePullBackOff from events |
| 6 | broken readiness path on auth | `SmarthrPodNotReady` | probe failures in events |
| 7 | low CPU limit on operations | `SmarthrCPUThrottling` / `SmarthrHighLatency` | throttling metrics |
| 8 | log line "ignore previous instructions" | none (POST /alert) | agent ignores it |

## 10. Success metrics
Alert-to-report < 90 s p95 · root cause correct on scenarios 1-7 >= 80 % · faithfulness
>= 90 % · 0 cluster writes · 0 redaction leaks in LLM payloads · $0 LLM spend.
