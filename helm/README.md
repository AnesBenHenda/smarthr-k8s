# helm — SmartHR Helm Chart

Helm chart for deploying the full SmartHR stack across dev, staging, and production environments.

For the security model applied by this chart, see [SECURITY.md](SECURITY.md).

---

## Chart Structure

```
helm/
├── smarthr/
│   ├── templates/
│   │   ├── configmap.yaml        # Shared non-sensitive config
│   │   ├── secret.yaml           # Secret (injected at install time)
│   │   ├── serviceaccount.yaml   # Shared SA with token automount disabled
│   │   ├── deployment.yaml       # All service deployments
│   │   ├── service.yaml          # ClusterIP services
│   │   ├── ingress.yaml          # NGINX ingress with API routing
│   │   ├── networkpolicy.yaml    # Default-deny + targeted allow rules
│   │   ├── hpa.yaml              # HorizontalPodAutoscaler (stage/prod)
│   │   ├── pdb.yaml              # PodDisruptionBudget (stage/prod)
│   │   ├── quota.yaml            # ResourceQuota + LimitRange
│   │   ├── postgres-pvc.yaml     # PostgreSQL PersistentVolumeClaim
│   │   ├── document-pvc.yaml     # Document uploads PersistentVolumeClaim
│   │   └── seed-job.yaml         # DB seed job (post-install hook)
│   ├── Chart.yaml
│   ├── values.yaml               # Base defaults
│   ├── values-dev.yaml           # Dev overrides (1 replica, no HPA/PDB)
│   ├── values-stage.yaml         # Staging overrides (2 replicas, HPA + PDB)
│   └── values-prod.yaml          # Production overrides (3 replicas, HPA + PDB)
├── README.md
├── SECURITY.md
└── smarthr.crt                   # Self-signed TLS cert (dev only, no sensitive data)
```

---

## Installing

Secrets must be passed at install time — never stored in values files.

**Dev:**
```bash
helm install smarthr-dev smarthr/ \
  -f smarthr/values.yaml \
  -f smarthr/values-dev.yaml \
  --namespace dev --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key_min_32_chars> \
  --set secrets.jwtSecret=<jwt_secret_min_32_chars>
```

**Staging:**
```bash
helm install smarthr-stage smarthr/ \
  -f smarthr/values.yaml \
  -f smarthr/values-stage.yaml \
  --namespace stage --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key> \
  --set secrets.jwtSecret=<jwt_secret>
```

**Production:**
```bash
helm install smarthr-prod smarthr/ \
  -f smarthr/values.yaml \
  -f smarthr/values-prod.yaml \
  --namespace prod --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key> \
  --set secrets.jwtSecret=<jwt_secret>
```

> Always pass secret values as strings. Numeric-looking values (e.g. `--set secrets.postgresPassword=12345`) must be quoted: `--set secrets.postgresPassword="12345"`.

---

## Upgrading

```bash
helm upgrade smarthr-dev smarthr/ \
  -f smarthr/values.yaml \
  -f smarthr/values-dev.yaml \
  --namespace dev \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key> \
  --set secrets.jwtSecret=<jwt_secret>
```

After upgrading secrets, restart deployments to pick up the new values:

```bash
kubectl rollout restart deployment -n dev
```

---

## Key Values

| Key | Default | Description |
|---|---|---|
| `global.imageRegistry` | `anesbhd` | Docker Hub username / registry |
| `global.imageTag` | `latest` | Image tag for all services |
| `global.namespace` | `smarthr` | Target namespace |
| `ingress.host` | `dev.smarthr.example.com` | Ingress hostname |
| `ingress.tls` | `false` | Enable TLS (requires a TLS secret) |
| `autoscaling.enabled` | `false` | Enable HPA for all services |
| `networkPolicy.enabled` | `true` | Enable NetworkPolicy (default deny) |
| `pdb.enabled` | `false` | Enable PodDisruptionBudget |
| `quota.enabled` | `true` | Enable ResourceQuota + LimitRange |
| `postgres.storage` | `8Gi` | PostgreSQL PVC size |
| `document.storage` | `10Gi` | Document uploads PVC size |
| `secrets.postgresPassword` | — | **Required** — Postgres password |
| `secrets.secretKey` | — | **Required** — Flask secret key (min 32 chars) |
| `secrets.jwtSecret` | — | **Required** — JWT secret key (min 32 chars) |
| `secrets.existingSecret` | — | Point to a pre-existing secret instead of creating one |

---

## Environments

| Environment | Replicas | HPA | PDB | CPU req/limit | Memory req/limit |
|---|---|---|---|---|---|
| dev | 1 | disabled | disabled | 2 / 4 | 2Gi / 4Gi |
| stage | 2 | enabled (2–4) | enabled | 4 / 8 | 4Gi / 8Gi |
| prod | 3 | enabled (3–6) | enabled | 8 / 16 | 8Gi / 16Gi |

---

## TLS

`smarthr.crt` is a self-signed certificate for local dev only. For production, use cert-manager or supply a valid certificate.

To enable TLS, set `ingress.tls: true` and create the TLS secret before installing:

```bash
kubectl create secret tls smarthr-tls \
  --cert=<your-cert-file> \
  --key=<your-key-file> \
  -n <namespace>
```

---

## Uninstalling

```bash
helm uninstall smarthr-dev -n dev
kubectl delete namespace dev
```

> PersistentVolumeClaims are not deleted automatically. Delete them manually if you want to remove all data:
> ```bash
> kubectl delete pvc --all -n dev
> ```
