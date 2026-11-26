# External Secrets cert-controller OOMKilled at 32Mi

- origin: real
- date: 2026-11-26
- services: external-secrets-cert-controller
- alerts: none (found with kubectl get pods)

## Symptoms
The ESO cert-controller pod was in CrashLoopBackOff right after install. Last terminated
reason OOMKilled, exit code 137. ExternalSecrets stayed unsynced because the webhook
certificate was not ready, so the dev Secret was missing.

## Cause
The low-memory profile set the cert-controller memory limit to 32Mi, below what it needs
at startup to build its caches.

## Fix
Raised the cert-controller memory request to 48Mi and limit to 128Mi in
argo-server/eso-dev.yaml. After the sync the webhook became ready and secrets synced.
