# Logins fail with 401 after a JWT secret rotation

- origin: synthetic
- date: 2026-10-30
- services: smarthr-auth, smarthr-employee, smarthr-operations
- alerts: SmarthrHighAuthFailureRate, SmarthrHighInvalidTokenRate

## Symptoms
The 401/403 ratio at the ingress jumped above 80 % for smarthr-auth. Auth logs showed
"token validation failed: Signature verification failed". Pods were healthy and ready with
no restarts.

## Cause
JWT_SECRET was rotated in Vault. The ExternalSecret refreshed the Kubernetes Secret, but
running pods kept the old value in their environment, so tokens signed with the new
secret failed verification in services still using the old one (secret mismatch).

## Fix
Restarted the affected Deployments so every service reads the same JWT_SECRET. Follow-up:
roll pods automatically on Secret change (checksum annotation) and rotate secrets only
together with a rollout.
