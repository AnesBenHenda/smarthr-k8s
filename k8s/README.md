# k8s — Raw Kubernetes Manifests

Plain Kubernetes YAML manifests for deploying SmartHR. Useful for direct `kubectl` workflows or GitOps tools like ArgoCD.

---

## Structure

```
k8s/
├── namespace/          # smarthr namespace
├── configmap/          # Non-sensitive shared config
├── secrets/            # Placeholder base64 values — replace before applying
├── postgres/           # PostgreSQL PVC, Deployment, Service
├── redis/              # Redis PVC, Deployment, Service
├── jobs/               # DB seed Job (ArgoCD PreSync hook)
├── auth-service/
├── employee-service/
├── operations-service/
├── recruitment-service/
├── document-service/
├── dashboard-service/
├── frontend/
├── ingress/            # NGINX Ingress with API routing
├── kind-config.yaml    # kind cluster definition (1 control-plane, 2 workers)
└── applycmds.txt       # Ordered kubectl apply reference
```

---

## Applying

Apply in the order listed in [`applycmds.txt`](applycmds.txt). The namespace must exist before any other resource.

```bash
kubectl apply -f namespace/namespace.yaml
kubectl apply -f configmap/configmap.yaml
kubectl apply -f secrets/secrets.yaml
kubectl apply -f postgres/postgres.yaml
kubectl apply -f jobs/seed-job.yaml
kubectl apply -f redis/redis.yaml
# ... (see applycmds.txt for the full list)
```

---

## Secrets

`secrets/secrets.yaml` contains **placeholder** base64 values only. Before applying:

1. Generate real values:
   ```bash
   echo -n "your-strong-password" | base64
   ```
2. Replace the placeholder values in the file.
3. Apply and **do not commit** the modified file.

For production, use an external secrets manager (AWS Secrets Manager, HashiCorp Vault + ExternalSecrets Operator).

---

## Ingress

The ingress routes all `/api/*` paths to the appropriate backend service and falls back to the frontend SPA for all other paths. Requires the [NGINX Ingress Controller](https://kubernetes.github.io/ingress-nginx/).

TLS is commented out by default. Uncomment the `tls` block in `ingress/ingress.yaml` and provide a `smarthr-tls` secret (e.g. via cert-manager) to enable HTTPS.

---

## Local Cluster (kind)

```bash
kind create cluster --config kind-config.yaml
```

The config provisions one control-plane node and two worker nodes.
