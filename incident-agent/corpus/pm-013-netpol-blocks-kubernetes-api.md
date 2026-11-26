# Fluent Bit and Grafana sidecar time out talking to the Kubernetes API

- origin: real
- date: 2026-11-26
- services: fluent-bit, grafana
- alerts: none

## Symptoms
Fluent Bit logged timeouts on the kubernetes metadata filter, so logs had no app or pod
labels. The Grafana dashboard sidecar could not list ConfigMaps.

## Cause
The egress NetworkPolicy allowed the API server through a namespaceSelector on port 443.
After DNAT the real endpoint is the control-plane node IP on port 6443, which that rule
does not match.

## Fix
Allowed egress with an ipBlock for the kind network (172.19.0.0/16) on TCP 6443. The same
rule is needed for the incident agent namespace.
