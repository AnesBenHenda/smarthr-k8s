# Dashboard 5xx caused by slow employee upstream

- origin: synthetic
- date: 2026-11-16
- services: smarthr-dashboard, smarthr-employee
- alerts: SmarthrHighErrorRate, SmarthrHighLatency

## Symptoms
About 30 % of dashboard requests returned 5xx at the ingress. Dashboard logs showed
"upstream smarthr-employee timed out after 5s". Dashboard pods were healthy.

## Cause
Dashboard aggregates data from the employee service. Employee was slow because it was
CPU-throttled, so dashboard calls timed out and returned 502/504.

## Fix
Fixed the employee CPU limit (see the throttling postmortem) and added a cache and a
shorter fallback path in the dashboard for employee timeouts.
