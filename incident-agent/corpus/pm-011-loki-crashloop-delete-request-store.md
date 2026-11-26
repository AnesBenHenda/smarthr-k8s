# Loki CrashLoopBackOff: compactor delete_request_store missing

- origin: real
- date: 2026-11-26
- services: loki
- alerts: none (logging namespace is not covered by Smarthr alerts)

## Symptoms
The Loki single-binary pod restarted in a loop right after the first sync. Its log said
the compactor configuration was invalid when retention is enabled.

## Cause
Loki 3.x requires compactor.delete_request_store when retention_enabled is true. The
values file enabled retention without it.

## Fix
Added delete_request_store: filesystem to the compactor block in
monitoring/loki-values-dev.yaml. Loki started and retention works.
