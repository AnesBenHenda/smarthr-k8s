# Jaeger CrashLoopBackOff and unreachable collector

- origin: real
- date: 2026-11-26
- services: jaeger
- alerts: none

## Symptoms
The Jaeger all-in-one pod restarted repeatedly; liveness checks failed. After it started,
services in dev still could not reach the collector on 4318.

## Cause
Jaeger 2.x needs an http endpoint configured for the healthcheckv2 extension, otherwise the
probes have nothing to hit. Separately, the NetworkPolicies selected the label
jaeger-collector, but the pod label app.kubernetes.io/name is jaeger, so no traffic was
allowed.

## Fix
Set healthcheckv2.http.endpoint to 0.0.0.0:13133 and changed the NetworkPolicy selectors
to app.kubernetes.io/name: jaeger. Note: Jaeger 2.x only serves the /api/v3 query API.
