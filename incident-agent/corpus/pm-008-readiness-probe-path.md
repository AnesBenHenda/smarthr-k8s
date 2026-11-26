# Auth never ready after the health endpoint was renamed

- origin: synthetic
- date: 2026-11-02
- services: smarthr-auth
- alerts: SmarthrPodNotReady

## Symptoms
smarthr-auth pods were Running with zero restarts but never Ready. Events showed
"Readiness probe failed: HTTP probe failed with statuscode: 404" every 10 seconds.

## Cause
The application renamed its health endpoint, but the readinessProbe httpGet path in the
chart still pointed to the old path, which now returns 404.

## Fix
Updated the readinessProbe path in the chart values to the new endpoint and synced.
Follow-up: keep probe paths next to the route definitions and test them in CI.
