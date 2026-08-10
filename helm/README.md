# helm — SmartHR Helm Chart

Helm chart for deploying the full SmartHR stack across dev, staging, and production environments.

---

## Chart Structure

```
helm/
├── smarthr/
│   ├── templates/
│   │   ├── configmap.yaml
│   │   ├── secret.yaml
│   │   ├── deployment.yaml
│   │   ├── service.yaml
│   │   ├── ingress.yaml
│   │   ├── hpa.yaml
│   │   ├── postgres-pvc.yaml
│   │   └── seed-job.yaml
│   ├── Chart.yaml
│   ├── values.yaml          # Base defaults
│   ├── values-dev.yaml      # Dev overrides (1 replica, no HPA)
│   ├── values-stage.yaml    # Staging overrides (2 replicas, HPA enabled)
│   └── values-prod.yaml     # Production overrides (3 replicas, HPA enabled)
├── smarthr.crt              # Self-signed TLS cert (dev only)
└── smarthr.key              # TLS private key — do not commit real keys
```

---

## Installing

Secrets must be passed at install time — never stored in values files.

**Dev:**
```bash
helm upgrade --install smarthr smarthr/ \
  -f smarthr/values.yaml \
  -f smarthr/values-dev.yaml \
  --namespace smarthr --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key_min_32_chars> \
  --set secrets.jwtSecret=<jwt_secret_min_32_chars>
```

**Staging:**
```bash
helm upgrade --install smarthr smarthr/ \
  -f smarthr/values.yaml \
  -f smarthr/values-stage.yaml \
  --namespace smarthr --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key> \
  --set secrets.jwtSecret=<jwt_secret>
```

**Production:**
```bash
helm upgrade --install smarthr smarthr/ \
  -f smarthr/values.yaml \
  -f smarthr/values-prod.yaml \
  --namespace smarthr --create-namespace \
  --set secrets.postgresPassword=<password> \
  --set secrets.secretKey=<secret_key> \
  --set secrets.jwtSecret=<jwt_secret>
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
| `postgres.storage` | `8Gi` | PostgreSQL PVC size |
| `secrets.postgresPassword` | — | **Required** — Postgres password |
| `secrets.secretKey` | — | **Required** — Flask secret key |
| `secrets.jwtSecret` | — | **Required** — JWT secret key |

---

## Environments

| Environment | Replicas | HPA | CPU Target |
|---|---|---|---|
| dev | 1 | disabled | — |
| stage | 2 | enabled (2–4) | 70% |
| prod | 3 | enabled (3–6) | 70% |

---

## TLS

`smarthr.crt` and `smarthr.key` are a **self-signed** certificate for local dev only. For production, use cert-manager or supply a valid certificate.

To enable TLS, set `ingress.tls: true` and create the TLS secret:

```bash
kubectl create secret tls smarthr-tls \
  --cert=smarthr.crt \
  --key=smarthr.key \
  -n smarthr
```

---

## Uninstalling

```bash
helm uninstall smarthr -n smarthr
kubectl delete namespace smarthr
```
