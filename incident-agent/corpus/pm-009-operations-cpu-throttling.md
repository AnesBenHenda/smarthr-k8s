# Operations service slow because of CPU throttling

- origin: synthetic
- date: 2026-11-11
- services: smarthr-operations
- alerts: SmarthrCPUThrottling, SmarthrHighLatency

## Symptoms
p95 latency for operations rose above 2 seconds. container_cpu_cfs_throttled_periods_total
showed about 75 % of CPU periods throttled. No restarts, no errors in logs.

## Cause
The CPU limit was lowered to 20m to fit the namespace ResourceQuota. Under normal load the
container needed several times that, so the kernel throttled it.

## Fix
Raised the operations CPU limit to 200m and lowered another workload's request to stay in
the quota. CPU limits under 100m are now reviewed in PRs.
