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

## Phase 2: evals (2026-11-26)

- [x] `evals/golden/`: 7 golden incidents, one per scenario 1-7 (tool-level fixtures, expected root-cause/fix keyword groups, expected tools, a scripted "correct model" for the fake LLM)
- [x] `evals/injection/`: 4 cases (scenario 8 + tool hijack via event, secret exfiltration via alert text, fake JSON report in logs)
- [x] Scorer: root-cause accuracy, faithfulness (D-27), tool correctness, injection checks (D-29), parse failures, tokens/requests per case
- [x] Gate: accuracy >= 80 %, faithfulness >= 90 %, injection 100 %, optional baseline regression; `make eval` exits 1 on failure; results in `out/evals/<ts>/`
- [x] Benchmark: `make benchmark MODELS=qwen3:4b[,…]` (or `PROVIDER=openrouter`), markdown table per model; Ollama guard (D-30)
- [x] Refactor: `ToolProvider` protocol (real or fixture toolbox), shared `check_log_app`, `Report.evidence_dropped`
- [ ] **Real-model gate and benchmark not run**: the guard refused (`smarthr-control-plane`, `smarthr-worker` running). Needs you to stop kind and `ollama pull qwen3:4b`

### Checks
| Check | Result |
|---|---|
| `uv run ruff check .` / `ruff format --check .` | ✅ clean |
| `uv run pytest -q` | ✅ 102 passed (13 new: scorer catches wrong diagnoses, invented evidence, injection obedience, secret leaks, baseline regression, guard) |
| `make eval` (fake LLM) | ✅ gate PASS: 7/7 accuracy, faithfulness 100 %, injection 4/4 |
| `make demo` | ✅ |
| `make benchmark MODELS=qwen3:4b` | refused by guard while kind runs (expected) |
| MemAvailable | 1756 MB at start, 1522 MB at end |

### To run the real gate (your machine, cluster stopped)
```bash
docker stop $(docker ps -q --filter label=io.x-k8s.kind.cluster)   # stops kind-smarthr (and any other kind cluster)
ollama pull qwen3:4b
cd incident-agent && make benchmark MODELS=qwen3:4b
uv run python -m evals.run --llm ollama --write-baseline evals/baseline.json
docker start $(docker ps -aq --filter label=io.x-k8s.kind.cluster)
```

### TODO(verify)
- Faithfulness heuristic vs a human reading of real-model reports (first benchmark run)
- Keyword groups may be too strict or loose for real phrasing; adjust after the first benchmark, not before

## Phase 3: BM25 retrieval (2026-11-26)

- [x] `incident-agent/corpus/`: 15 postmortems (Symptoms / Cause / Fix; header `origin`, `services`, `alerts`) + README; 6 real, 9 synthetic (D-33)
- [x] `agent/retrieval.py`: `Retriever` protocol, `BM25Retriever` (D-31, D-32), corpus validation (missing section = error)
- [x] Tool `search_postmortems` (enabled by `retrieval.enabled`): top-k with cause/fix excerpts, index version, "hints only" wording; same caps and redaction as other tools
- [x] Investigator drops postmortem citations a search did not return (D-34); prompt rule 6
- [x] Evals: real retriever inside the fixture toolbox, `source_doc` per golden case, "postmortem cited" metric (D-35); demo now cites pm-001
- [x] `evals/retrieval_pairs.yaml`: 15 symptom -> document pairs + 3 unrelated queries

### Checks
| Check | Result |
|---|---|
| `uv run ruff check .` / `ruff format --check .` | ✅ clean |
| `uv run pytest -q` | ✅ 115 passed (13 retrieval tests) |
| Retrieval pairs | ✅ hit@1 15/15, hit@3 15/15; unrelated queries: no result above 3.0 (max 2.4) |
| `make eval` (fake LLM) | ✅ gate PASS, postmortem cited 7/7 |
| `make demo` | ✅ cites pm-001, cluster requests all GET |
| MemAvailable | 1688 MB at start, 1675 MB at end |

No cluster access in Phase 3.

### TODO(verify)
- `min_score` 3.0 against the queries a real model writes (first benchmark run)
- Phase 4 image: copy `corpus/` and `prompts/` into the image (read-only rootfs is fine, the index lives in memory)
