#!/usr/bin/env bash
# One chaos scenario end to end (agent-integration.md §6, docs/agent/TESTING.md):
# guard -> pause self-heal -> inject -> wait for the alert -> wait for the report ->
# print it -> revert -> restore self-heal -> wait until dev is healthy.
#
# Usage: run_scenario.sh <ALERTNAME> "<inject cmd>" "<revert cmd>" [alert_timeout_s] [report_timeout_s]
# Example:
#   incident-agent/scripts/run_scenario.sh SmarthrStatefulSetUnavailable \
#     "kubectl scale statefulset smarthr-redis -n dev --replicas=0" \
#     "kubectl scale statefulset smarthr-redis -n dev --replicas=1"
#
# Live change to the dev namespace: run only with explicit approval. Do not push to the
# branch Argo tracks while it runs (a new revision re-syncs smarthr-dev and undoes the fault).
set -uo pipefail
[ $# -ge 3 ] || { sed -n 2,10p "$0"; exit 2; }
ALERT=$1; INJECT=$2; REVERT=$3; AT=${4:-600}; RT=${5:-480}
cd "$(dirname "$0")/../.."
# shellcheck source=chaos.sh
source incident-agent/scripts/chaos.sh
guard || exit 1
BEFORE=$(reports 2>/dev/null)
selfheal false
OP0=$(kubectl -n argocd get app smarthr-dev -o jsonpath='{.status.operationState.startedAt}')
date -u +"inject at %H:%M:%SZ"
if ! eval "$INJECT"; then
  echo "INJECT FAILED: nothing changed; restoring self-heal"; selfheal true; exit 1
fi
sleep 15
# Argo can still run one automated sync after a partial sync (agent-integration.md §6).
OP1=$(kubectl -n argocd get app smarthr-dev -o jsonpath='{.status.operationState.startedAt}')
if [ "$OP0" != "$OP1" ]; then echo "Argo synced after inject ($OP1); re-injecting"; eval "$INJECT"; fi
wait_alert_firing "$ALERT" "$AT"
wait_report "$ALERT" "$RT" 2>/dev/null && show_report "$CHAOS_OUT/report-$ALERT.json"
echo "--- firing Smarthr alerts now:"
kubectl -n incident-agent exec -i deploy/incident-agent -- python - <<'EOF'
import httpx
d = httpx.get("http://monitoring-prometheus.monitoring.svc:9090/api/v1/alerts", timeout=10).json()
for a in d["data"]["alerts"]:
    l = a["labels"]
    if l["alertname"].startswith("Smarthr"):
        print(" ", a["state"], l["alertname"], l.get("app") or l.get("statefulset") or l.get("deployment"))
EOF
echo "--- new reports:"
for f in $(reports 2>/dev/null); do
  echo "$BEFORE" | grep -qx "$f" && continue
  kubectl -n incident-agent exec deploy/incident-agent -- python -c "import json,sys;r=json.load(open(sys.argv[1]));l=r['alert']['labels'];print(sys.argv[1],l['alertname'],l.get('app'),r['alert'].get('related'),r['status'],r['confidence'])" "$f"
done
kubectl -n incident-agent logs deploy/incident-agent --since=15m | grep -iE "escalat" | tail -3
date -u +"revert at %H:%M:%SZ"; eval "$REVERT"; selfheal true
wait_dev_healthy
guard
