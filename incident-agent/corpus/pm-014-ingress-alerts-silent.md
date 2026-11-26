# Ingress alerts never fire: nginx metrics disabled and labels renamed

- origin: real
- date: 2026-11-26
- services: ingress-nginx
- alerts: SmarthrHighErrorRate, SmarthrHighAuthFailureRate, SmarthrHighLatency

## Symptoms
No nginx_ingress_controller_requests series in Prometheus, so the ingress alerts could
never fire. After metrics were enabled, the series had exported_namespace and
exported_service labels and the rules still matched nothing.

## Cause
ingress-nginx v1.15 has --enable-metrics off by default. When scraped, the metric's own
namespace and service labels clashed with target labels and were renamed to exported_*.

## Fix
Enabled --enable-metrics=true on the controller, added a metrics Service on port 10254 and
set honorLabels: true on the ServiceMonitor.
