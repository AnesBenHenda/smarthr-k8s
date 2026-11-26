# Postgres scaled to zero, every service returns 503

- origin: synthetic
- date: 2026-11-05
- services: smarthr-postgres, smarthr-auth, smarthr-employee
- alerts: SmarthrStatefulSetUnavailable, SmarthrHighErrorRate

## Symptoms
StatefulSet smarthr-postgres had no ready replicas and no pods. kube_statefulset_replicas
was 0. Events showed SuccessfulDelete of pod smarthr-postgres-0. Services logged
"could not connect to server: Connection refused" for smarthr-postgres port 5432 and
returned 5xx.

## Cause
The StatefulSet was scaled to 0 replicas by hand while ArgoCD selfHeal was paused for a
test, and it was not scaled back.

## Fix
Scaled smarthr-postgres back to 1 replica by re-enabling selfHeal so ArgoCD restored the
chart value. Rule: always restore the Application after a selfHeal pause.
