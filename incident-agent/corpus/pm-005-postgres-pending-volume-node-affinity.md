# Postgres pod Pending after a kind worker node was removed

- origin: real
- date: 2026-11-26
- services: smarthr-postgres, smarthr-redis
- alerts: SmarthrStatefulSetUnavailable, SmarthrPodNotReady

## Symptoms
smarthr-postgres-0 stayed Pending. Events: "1 node(s) had volume node affinity conflict".
The PVC was Bound to a local-path PersistentVolume.

## Cause
kind's local-path provisioner creates PVs pinned to one node. The worker node that held
the volume was removed to save memory, so the pod could not be scheduled anywhere.

## Fix
The volumes were empty in dev, so the PVCs were deleted and recreated on the remaining
node through an ArgoCD sync. With real data, restore from backup instead. Keep the kind
cluster single-node so volumes cannot be stranded.
