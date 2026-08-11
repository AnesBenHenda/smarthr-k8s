# Security Approach — SmartHR Helm Chart

This document describes the security controls implemented in the SmartHR Helm chart and the reasoning behind each decision.

---

## Overview

The security model is built around four principles:

1. **Least privilege** — every component gets only what it needs to function, nothing more
2. **Default deny** — network traffic is blocked by default, then selectively opened
3. **Immutable containers** — the container filesystem is read-only at runtime
4. **No secrets in version control** — secrets are injected at install time, never stored in values files

---

## 1. ServiceAccount

A single shared ServiceAccount (`<release>-sa`) is created for all pods in the release.

```yaml
automountServiceAccountToken: false
```

By default, Kubernetes mounts a token into every pod that can be used to query the Kubernetes API. None of the SmartHR services (Flask backends, frontend, postgres, redis) ever need to talk to the Kubernetes API, so the token mount is disabled entirely. This eliminates a common attack vector where a compromised container could be used to enumerate or modify cluster resources.

No Roles or RoleBindings are created — there are no Kubernetes API permissions to grant.

---

## 2. Network Policy

`networkPolicy.enabled: true` by default.

The namespace starts with a **default-deny-all** policy that blocks all ingress and egress for every pod. Traffic is then opened up only for the specific flows the application needs.

### Traffic map

```
Internet
  └── ingress-nginx
        ├── → frontend        :80
        ├── → auth            :5000
        ├── → employee        :5000
        ├── → operations      :5000
        ├── → recruitment     :5000
        ├── → document        :5000
        └── → dashboard       :5000

backend services → postgres   :5432
backend services → redis       :6379
seed job         → postgres   :5432
all pods         → kube-dns   :53  (UDP/TCP)
```

### Policies created

| Policy | Selects | Direction | Allows |
|---|---|---|---|
| `default-deny` | all pods | Ingress + Egress | nothing (baseline block) |
| `allow-dns` | all pods | Egress | kube-system :53 UDP/TCP |
| `allow-ingress-to-<service>` | each backend | Ingress | ingress-nginx namespace → :5000 |
| `allow-ingress-to-frontend` | frontend | Ingress | ingress-nginx namespace → :80 |
| `allow-backends-to-postgres` | postgres | Ingress | all backend pods + seed job → :5432 |
| `allow-backends-to-redis` | redis | Ingress | all backend pods → :6379 |
| `allow-backends-egress` | backend component | Egress | → postgres :5432, → redis :6379 |
| `allow-seed-egress` | seed job | Egress | → postgres :5432 |

### What is intentionally blocked

- Frontend cannot make outbound connections to postgres, redis, or any backend service
- Postgres and redis have no egress — they only accept inbound connections
- Backend services cannot reach each other directly (no service-to-service calls)
- No pod can reach the internet or any external endpoint

---

## 3. Container Security Context

Applied to all Flask services and the seed job.

**Pod level:**
```yaml
runAsNonRoot: true
runAsUser: 1000
fsGroup: 1000
```

**Container level:**
```yaml
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
```

- `runAsNonRoot` — the container process cannot run as root
- `readOnlyRootFilesystem` — the container image is immutable at runtime; an attacker who achieves code execution cannot write to the filesystem
- `allowPrivilegeEscalation: false` — the process cannot gain more privileges than it started with (no setuid binaries)
- `drop: ["ALL"]` — all Linux capabilities are dropped; the process has no special OS-level permissions

### Writable paths via emptyDir

`readOnlyRootFilesystem` requires explicit writable mounts for any path the process needs to write to. These are all `emptyDir` volumes (ephemeral, in-memory, not persisted):

| Service | Writable path | Reason |
|---|---|---|
| All Flask services | `/tmp` | gunicorn worker temp files |
| All Flask services | `/app/uploads` | `factory.py` calls `os.makedirs` on startup |
| document-service | `/app/uploads` | actual file uploads (backed by PVC, not emptyDir) |
| frontend | `/var/cache/nginx` | nginx cache |
| frontend | `/var/run` | nginx PID file |
| seed job | `/tmp` | Python temp files |

### Postgres and Redis

Postgres runs as root internally (the official image handles its own user switching via `gosu`) — forcing `runAsNonRoot` breaks the `chown` on the data directory. The security trade-off is accepted here since postgres is not exposed outside the cluster and is protected by NetworkPolicy.

Redis runs with `runAsUser: 999` (the redis user in the alpine image) and `allowPrivilegeEscalation: false` / `drop: ALL`.

---

## 4. Secrets Management

Secrets are **never stored in values files**. They are passed at install time via `--set` flags:

```bash
helm install smarthr ./smarthr \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<key> \
  --set secrets.jwtSecret=<secret>
```

The chart generates a Kubernetes `Secret` from these values. The `DATABASE_URL` is constructed from the password at template render time so services only need to reference a single secret key.

All secret values are coerced to strings via `| toString` before rendering to prevent Helm's YAML type inference from corrupting numeric-looking values (e.g. `46579` being treated as `int64` and rendered as `%!s(int64=46579)`).

For production, replace `--set` with the External Secrets Operator pulling from AWS Secrets Manager — the `secrets.existingSecret` value lets you point the chart at a pre-existing secret without the chart creating one.

---

## 5. PodDisruptionBudget

`pdb.enabled: false` in dev, `true` in stage and prod.

Each service gets a PDB with `minAvailable: 1`. This ensures that during node drains or rolling updates, at least one replica of every service remains available. Without this, a drain on the node running the only replica of a service would take it down completely.

---

## 6. ResourceQuota + LimitRange

`quota.enabled: true` in all environments.

**LimitRange** sets default resource requests and limits on every container that doesn't specify its own. This prevents unbounded resource consumption from misconfigured or rogue containers.

**ResourceQuota** caps the total resources the entire namespace can consume:

| Environment | CPU Request | CPU Limit | Memory Request | Memory Limit | Max Pods |
|---|---|---|---|---|---|
| dev | 2 | 4 | 2Gi | 4Gi | 30 |
| stage | 4 | 8 | 4Gi | 8Gi | 50 |
| prod | 8 | 16 | 8Gi | 16Gi | 100 |

This prevents a single bad deployment from consuming all cluster resources and affecting other namespaces.

---

## What is not implemented (and why)

| Control | Status | Reason |
|---|---|---|
| RBAC Roles | Not needed | No service talks to the Kubernetes API |
| Per-service ServiceAccounts | Not needed | No service needs different permissions from another |
| TLS between services | Not implemented | All service-to-service traffic is inside the cluster namespace; NetworkPolicy provides isolation |
| Image signing / admission | Out of scope | Requires cluster-level tooling (Kyverno, OPA) |
| External Secrets Operator | Recommended for prod | Requires ESO installed in the cluster |
| cert-manager / real TLS | Recommended for prod | Self-signed cert included for dev only |
