# Security — SmartHR Helm Chart

This document describes the security model applied to the SmartHR Helm chart.

---

## Principles

1. **Least privilege** — every component gets only what it needs, nothing more
2. **Default deny** — all network traffic is blocked by default and selectively opened
3. **Immutable containers** — container filesystems are read-only at runtime
4. **No secrets in version control** — secrets are injected at deploy time, never stored in files

---

## ServiceAccount

A dedicated ServiceAccount is created per release with `automountServiceAccountToken: false`.

Kubernetes mounts an API token into every pod by default. Since no SmartHR service needs to communicate with the Kubernetes API, the token mount is disabled entirely. This removes a common lateral movement vector where a compromised container could query or modify cluster state.

No Roles or ClusterRoles are created — there are no API permissions to grant.

---

## Network Policy

Network policies are enabled by default (`networkPolicy.enabled: true`).

A **default-deny-all** policy blocks all ingress and egress across the namespace. Traffic is then opened only for the specific flows the application requires. Services cannot reach each other arbitrarily — each allowed path is explicitly defined.

DNS egress to the cluster DNS resolver is permitted for all pods so service discovery works.

### What is blocked by design

- The frontend has no egress to backend services or the database
- Database and cache pods have no egress — they only accept inbound connections
- Backend services cannot call each other directly
- No pod can reach external internet endpoints

---

## Container Security

All application containers run with the following controls:

- **Non-root user** — processes run as an unprivileged user (UID 1000)
- **Read-only root filesystem** — the container image cannot be modified at runtime
- **No privilege escalation** — processes cannot gain more privileges than they start with
- **All Linux capabilities dropped** — no special OS-level permissions

Writable paths required by the application (temp directories, upload directories) are provided via ephemeral in-memory volumes that are not persisted and do not affect the immutability of the container image.

---

## Secrets Management

Secrets are never stored in values files or committed to version control. They are passed at install time:

```bash
helm install smarthr ./smarthr \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<key> \
  --set secrets.jwtSecret=<secret>
```

All secret values are explicitly coerced to strings at template render time to prevent type inference issues.

For production deployments, the recommended approach is to use the **External Secrets Operator** integrated with a secrets manager (e.g. AWS Secrets Manager). The chart supports pointing to a pre-existing secret via `secrets.existingSecret` so the chart does not need to manage secret creation at all.

---

## Availability Controls

### PodDisruptionBudget

Enabled in staging and production (`pdb.enabled: true`). Each service has a PDB ensuring at least one replica remains available during node drains or rolling updates.

Disabled in development where single-replica deployments make a PDB meaningless.

### ResourceQuota and LimitRange

Enabled in all environments (`quota.enabled: true`).

A **LimitRange** sets default CPU and memory requests/limits on every container, preventing unbounded resource consumption from misconfigured workloads.

A **ResourceQuota** caps the total resources the namespace can consume, preventing a single bad deployment from starving other workloads in the cluster.

---

## Observability Extensions (dev only)

The dev environment adds an observability stack (`monitoring`, `logging`, `tracing` namespaces) for the AI incident agent. The following security controls apply.

### NetworkPolicies for observability namespaces

Each observability namespace has a **default-deny-all** policy. Explicit allows are defined in `monitoring/dev/networkpolicies/`:

| Namespace | Allowed inbound | Allowed outbound |
|---|---|---|
| `monitoring` | ingress-nginx → Grafana (:3000), Prometheus (:9090) | Scrape `dev` (:5000, :9187, :9121), `ingress-nginx` (:10254); Grafana → Loki (:3100), Jaeger (:16686); k8s API (:443); DNS |
| `logging` | Fluent Bit → Loki (:3100 internal); Grafana → Loki (:3100) | Loki (:3100 internal), k8s API (:443); DNS |
| `tracing` | `dev` → Jaeger OTLP (:4317/:4318); Grafana → Jaeger query (:16686) | DNS |

Alertmanager (D-56, `monitoring-prometheus-to-alertmanager` and `monitoring-allow-alertmanager`): Prometheus ↔ Alertmanager on :9093 and :8080 (config reloader metrics), and Alertmanager → `incident-agent` on :8000 only. In `incident-agent` the chart policy `incident-agent-allow-alertmanager-webhook` (flag `networkPolicy.alertmanagerWebhook`, on in dev only) allows ingress on :8000 from pods labelled `app.kubernetes.io/name: alertmanager` in `monitoring`. `POST /alert` has no authentication: the network policy is the control. Grafana is disabled in dev (its policies stay in Git, they select no pod while it is off).

### New egress rule in `dev` namespace

When `otel.enabled: true` (dev only, default: false), backend pods gain egress to the `tracing` namespace on ports 4317 and 4318 for OTLP trace export. This is blocked in stage and prod.

### Documented exceptions

| Component | Host access required | Reason |
|---|---|---|
| Fluent Bit | `/var/log/containers` (read-only hostPath) | Must read container log files from the node |
| Fluent Bit | Node network namespace | DaemonSet; runs on every node including control-plane |
| node-exporter | **Disabled** (low-memory profile) | Would require hostPID, hostNetwork, hostPath mounts |

Fluent Bit's hostPath access is scoped to `/var/log/containers` read-only. The chart's default RBAC grants the minimum ClusterRole permissions needed for the Kubernetes metadata filter (get/list/watch pods, namespaces, nodes).

### Grafana admin credential

The Grafana admin password is **not stored in Git**. It must be provided via:
- An ESO-synced `grafana-admin` Secret in the `monitoring` namespace (recommended), or
- An ArgoCD parameter override at sync time (`--helm-set grafana.adminPassword=...`).

The default chart password (`prom-operator`) must be rotated before exposing the Grafana ingress.

### Incident agent (`incident-agent` namespace, dev only)

| Control | Implementation |
|---|---|
| Read-only by construction | Every cluster client is GET-only in code (`incident-agent/agent/readonly.py`); a test fails on any write call |
| RBAC | One `Role` in `dev`: get/list `pods`, `pods/log`, `events`. No ClusterRole, no `secrets`, no write verbs |
| Pod hardening | uid/gid 1000, `runAsNonRoot`, `readOnlyRootFilesystem`, no privilege escalation, all capabilities dropped, `RuntimeDefault` seccomp; `/tmp` is a 64Mi `emptyDir` |
| NetworkPolicy | Default-deny in `incident-agent`. Ingress: Prometheus scrape (:8000). Egress: DNS, Prometheus (:9090), Loki (:3100), Jaeger query (:16686), Kubernetes API (kind network :6443), and only the LLM endpoint of the chosen provider (host Ollama :11434 or public :443). `monitoring`, `logging` and `tracing` allow ingress from `incident-agent` on those ports, and Prometheus may scrape it |
| Secrets | None for provider `none`/`ollama`. OpenRouter key from Vault `secret/smarthr/agent` via ESO, role `smarthr-agent-dev` bound to SA `incident-agent` |
| Report email (D-49, `mail.enabled`) | SMTP credentials and recipient from the same Vault path via ESO (never in Git or values). Egress to public IPv4 on TCP 587 only (Gmail has no fixed IP; private and cluster ranges excluded). Subject stripped of control characters (no header injection), subject and body redacted again; 20 mails/day, 1 per alert+app per 10 min |
| Data to the LLM | Every tool result is redacted (emails, tokens, DB URLs, ids) before it reaches the model; logs of document, employee and recruitment services are excluded by default |

---

## What is not implemented

| Control | Reason |
|---|---|
| Per-service ServiceAccounts | All services have identical (zero) API permissions — a shared SA is sufficient |
| RBAC Roles | No SmartHR service communicates with the Kubernetes API (the incident agent has its own read-only Role, above) |
| mTLS between services | In-cluster traffic within the namespace is isolated by NetworkPolicy |
| Image signing | Requires cluster-level admission tooling outside the scope of this chart |
| cert-manager | Recommended for production TLS — a self-signed certificate is included for local development only |
