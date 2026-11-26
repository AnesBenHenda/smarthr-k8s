# Redis evicted under node memory pressure

- origin: synthetic
- date: 2026-11-08
- services: smarthr-redis, smarthr-auth
- alerts: SmarthrStatefulSetUnavailable

## Symptoms
smarthr-redis had no ready pods for several minutes. Auth logs showed "Error 111
connecting to smarthr-redis:6379. Connection refused." Events showed the pod Evicted with
"The node was low on resource: memory".

## Cause
The kind node ran out of memory while a local model was loaded on the host. Redis had no
memory request, so it was among the first pods evicted.

## Fix
Set memory requests for redis equal to its limit so it is not a first eviction target,
and never run the local LLM benchmark while the cluster runs.
