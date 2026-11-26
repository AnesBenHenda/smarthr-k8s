


.
/# OTEL Follow-ups

Phase 3 wires the env vars (`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_TRACES_SAMPLER`,
`OTEL_TRACES_SAMPLER_ARG`, `OTEL_SERVICE_NAME`) into the pods for `auth`, `employee`
and `operations`. The env vars are present but traces will not flow until each service
runs with an OTEL SDK.

**Do not modify application source code in this repo.** The changes below belong in
the application repository (`smarthr/`).

## Per-service changes required (smarthr/ repo)

All backend services use Python 3.12, Flask, Gunicorn, and already have
`prometheus-client` in their `requirements.txt`. The steps below apply to each service.

### 1. Add OTEL packages to `requirements.txt`

```
opentelemetry-distro==0.52b0
opentelemetry-exporter-otlp-proto-http==1.31.0
opentelemetry-instrumentation-flask==0.52b0
opentelemetry-instrumentation-requests==0.52b0
opentelemetry-instrumentation-sqlalchemy==0.52b0
```

Adjust versions to the latest compatible set. Run `opentelemetry-bootstrap -a install`
after adding `opentelemetry-distro` to discover and pin all auto-instrumentation packages.

### 2. Change the Gunicorn startup command

The existing command in `helm/smarthr/templates/deployment.yaml` (non-Vault path) is:

```
gunicorn --bind 0.0.0.0:5000 --workers 2 wsgi:app
```

Replace with:

```
opentelemetry-instrument gunicorn --bind 0.0.0.0:5000 --workers 2 wsgi:app
```

This wraps Gunicorn with the OTEL auto-instrumentation agent. The agent reads
`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG`
and `OTEL_SERVICE_NAME` from the environment (injected by the Helm chart).

**Note:** With Vault Agent injection (`vaultAgent.enabled: true`), the command is
wrapped in `/bin/sh -c ". /vault/secrets/config && exec ..."`. That `exec` target
also needs to change to `opentelemetry-instrument gunicorn ...`.

### 3. Services to instrument (Phase 3 — initial set)

| Service | `OTEL_SERVICE_NAME` | Priority |
|---|---|---|
| auth | `auth` | P0 — login/token critical path |
| employee | `employee` | P1 — read-heavy CRUD |
| operations | `operations` | P1 — leave/attendance write path |

### 4. Services deferred to a later phase

| Service | Reason |
|---|---|
| recruitment | lower incident priority |
| document | file I/O spans need custom instrumentation |
| dashboard | already exposes `/metrics`; tracing adds less value |
| frontend | Nginx — requires a different OTEL approach (nginx-otel module) |

## Verifying traces reach Jaeger

After SDK setup, port-forward the Jaeger query UI:

```bash
kubectl port-forward -n tracing svc/jaeger-collector 16686:16686
```

Open `http://localhost:16686`, select service `auth` (or `employee`/`operations`),
and run a search. A successful trace shows spans for `gunicorn`, `flask`, `sqlalchemy`.

LogQL to correlate a trace ID with logs (once trace_id is added to log context):

```logql
{namespace="dev", app="smarthr-auth"} | json | trace_id="<id>"
```
