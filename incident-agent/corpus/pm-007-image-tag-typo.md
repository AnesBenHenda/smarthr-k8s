# Recruitment stuck in ImagePullBackOff after a tag typo

- origin: synthetic
- date: 2026-10-21
- services: smarthr-recruitment
- alerts: SmarthrImagePullBackOff, SmarthrDeploymentUnavailable

## Symptoms
The new recruitment pod stayed in ImagePullBackOff. Events: "Failed to pull image ...
not found" and "Back-off pulling image". The old ReplicaSet kept serving until it was
scaled down.

## Cause
The image tag in helm/smarthr/values-dev.yaml had a typo, so the tag did not exist in the
registry.

## Fix
Corrected the image tag to one that exists and let ArgoCD sync. Follow-up: CI checks that
every image tag in values files exists before merge.
