# SmarthrPodNotReady fires for a completed seed Job

- origin: real
- date: 2026-11-26
- services: smarthr-db-seed
- alerts: SmarthrPodNotReady

## Symptoms
SmarthrPodNotReady fired for pod smarthr-db-seed with an empty app label. The pod phase
was Succeeded and nothing was wrong with the application.

## Cause
Completed Job pods keep ready=false forever, and the rule did not exclude them.

## Fix
Added "unless kube_pod_status_phase{phase=\"Succeeded\"} == 1" to the rule. Treat alerts
with an empty app label as suspicious and check the pod phase first.
