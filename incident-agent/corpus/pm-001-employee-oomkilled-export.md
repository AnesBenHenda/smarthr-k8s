# Employee service OOMKilled during large exports

- origin: synthetic
- date: 2026-10-14
- services: smarthr-employee
- alerts: SmarthrPodOOMKilled, SmarthrPodRestartingTooOften

## Symptoms
smarthr-employee restarted every few minutes with CrashLoopBackOff. Pod status showed
last terminated reason OOMKilled with exit code 137. Working set memory climbed to the
memory limit just before each restart. Events showed BackOff restarting failed container.

## Cause
The memory limit (64Mi) was below the peak working set when HR exported large employee
lists. The kernel OOM killer terminated the container at the limit.

## Fix
Raised resources.limits.memory for employee to 192Mi in helm/smarthr/values-dev.yaml and
synced through ArgoCD. Added the export size to the load test. Watch
container_memory_working_set_bytes against the limit after memory-heavy releases.
