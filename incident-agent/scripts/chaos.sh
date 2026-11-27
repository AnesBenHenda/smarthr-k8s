#!/usr/bin/env bash
# Chaos helpers (agent-integration.md §6). Source this file, then call the functions.
set -uo pipefail
CHAOS_OUT=${CHAOS_OUT:-/tmp/chaos}; mkdir -p "$CHAOS_OUT"

guard() {
  [ "$(kubectl config current-context)" = kind-smarthr ] || { echo "WRONG CONTEXT"; return 1; }
  local avail; avail=$(free -m | awk '/Mem/{print $7}')
  echo "MemAvailable ${avail} MB"
  [ "$avail" -ge 700 ] || { echo "STOP: MemAvailable < 700 MB"; return 1; }
}

selfheal() {  # selfheal true|false
  kubectl patch application smarthr-dev -n argocd --type=merge \
    -p "{\"spec\":{\"syncPolicy\":{\"automated\":{\"prune\":true,\"selfHeal\":$1}}}}" >/dev/null
  echo "smarthr-dev selfHeal=$1"
}

# Query Prometheus from inside the agent pod (it has egress to Prometheus).
prom_alert() {  # prom_alert <alertname> -> prints "state activeAt labels" for matching alerts
  kubectl -n incident-agent exec -i deploy/incident-agent -- python - "$1" <<'EOF'
import sys, httpx
name = sys.argv[1]
d = httpx.get("http://monitoring-prometheus.monitoring.svc:9090/api/v1/alerts", timeout=10).json()
for a in d["data"]["alerts"]:
    if a["labels"]["alertname"] == name:
        l = a["labels"]
        print(a["state"], a["activeAt"], l.get("app", ""), l.get("pod", l.get("statefulset", l.get("deployment", ""))))
EOF
}

wait_alert_firing() {  # wait_alert_firing <alertname> <timeout_s>
  local name=$1 t=${2:-600} start=$SECONDS
  until prom_alert "$name" | grep -q '^firing'; do
    (( SECONDS - start > t )) && { echo "TIMEOUT waiting for $name"; return 1; }
    sleep 10
  done
  echo "FIRING after $((SECONDS - start))s: $(prom_alert "$name" | grep '^firing' | head -1)"
  date -u +%s > ${CHAOS_OUT}/firing_at
}

reports() { kubectl -n incident-agent exec deploy/incident-agent -- sh -c 'ls /tmp/agent/reports/*.json 2>/dev/null' ; }

wait_report() {  # wait_report <alertname> <timeout_s> ; needs BEFORE (list of reports before the fault)
  local name=$1 t=${2:-300} start=$SECONDS f
  while :; do
    for f in $(reports); do
      echo "$BEFORE" | grep -qx "$f" && continue
      if kubectl -n incident-agent exec deploy/incident-agent -- grep -q "\"alertname\": \"$name\"" "$f"; then
        local fired now; fired=$(cat ${CHAOS_OUT}/firing_at); now=$(date -u +%s)
        echo "REPORT $f (~$((now - fired))s after we saw firing)"
        kubectl -n incident-agent exec deploy/incident-agent -- cat "$f" > "${CHAOS_OUT}/report-$name.json"
        return 0
      fi
    done
    (( SECONDS - start > t )) && { echo "TIMEOUT waiting for report"; return 1; }
    sleep 5
  done
}

show_report() {
  python3 - "$1" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
print(f"status={r['status']} confidence={r['confidence']} tool_calls={r['tool_calls']} duration={r['duration_s']}s model={r['model']}")
for k in ("summary", "probable_cause", "suggested_fix"):
    print(f"{k}: {r[k]}")
for e in r["evidence"]:
    print(f"  - {e['tool']}: {e['finding']}")
print("postmortems:", r["postmortems"], "| note:", r["note"])
EOF
}

wait_dev_healthy() {
  local start=$SECONDS
  until [ "$(kubectl -n argocd get app smarthr-dev -o jsonpath='{.status.sync.status}/{.status.health.status}')" = "Synced/Healthy" ] \
        && ! kubectl get pods -n dev --no-headers | grep -vE "Running|Completed" | grep -q .; do
    (( SECONDS - start > 600 )) && { echo "TIMEOUT waiting for dev healthy"; return 1; }
    sleep 10
  done
  echo "dev healthy after $((SECONDS - start))s"
}
