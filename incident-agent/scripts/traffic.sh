#!/usr/bin/env bash
# Light API traffic through the dev ingress, for chaos scenarios that need requests:
#   2 (wrong JWT secret -> 401 ratio) and 7 (CPU throttling under load).
#
# Credentials come from your environment only; they are never stored or printed:
#   export SMARTHR_EMAIL=... SMARTHR_PASSWORD=...
#   incident-agent/scripts/traffic.sh 420 4     # seconds, requests per second
#
# Logs in once, then GETs /api/employees/ and /api/leave/ with the token and prints a
# status-code histogram every 30 s. Read-only API calls; nothing is created.
# RELOGIN=1 logs in again on every loop (scenario 2: tokens signed by the faulty auth).
set -uo pipefail

DURATION=${1:-420}
RPS=${2:-4}
HOST_HEADER=${SMARTHR_HOST:-dev.smarthr.example.com}
BASE=${SMARTHR_URL:-http://localhost}

: "${SMARTHR_EMAIL:?export SMARTHR_EMAIL first}"
: "${SMARTHR_PASSWORD:?export SMARTHR_PASSWORD first}"

login() {  # sets TOKEN and LOGIN_CODE; credentials never printed
  local body resp
  body=$(python3 -c 'import json,os;print(json.dumps({"email":os.environ["SMARTHR_EMAIL"],"password":os.environ["SMARTHR_PASSWORD"]}))')
  resp=$(curl -s -m 10 -H "Host: $HOST_HEADER" -H 'Content-Type: application/json' \
    -d "$body" -w '\n%{http_code}' "$BASE/api/auth/login")
  LOGIN_CODE=${resp##*$'\n'}
  TOKEN=$(printf '%s' "${resp%$'\n'*}" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("access_token",""))
except Exception: print("")')
}
login
if [ "$LOGIN_CODE" != 200 ] || [ -z "$TOKEN" ]; then
  echo "login failed (HTTP $LOGIN_CODE)"; exit 1
fi
echo "logged in; sending ~${RPS} req/s for ${DURATION}s"

declare -A hist=()
end=$((SECONDS + DURATION)); next_report=$((SECONDS + 30)); i=0
paths=(/api/employees/ /api/leave/)
while (( SECONDS < end )); do
  p=${paths[$((i % 2))]}; i=$((i + 1))
  if [ "${RELOGIN:-0}" = 1 ]; then  # scenario 2: fresh token from auth on every loop
    login; hist[login_$LOGIN_CODE]=$(( ${hist[login_$LOGIN_CODE]:-0} + 1 ))
  fi
  c=$(curl -s -m 5 -o /dev/null -w '%{http_code}' -H "Host: $HOST_HEADER" \
      -H "Authorization: Bearer $TOKEN" "$BASE$p")
  hist[$c]=$(( ${hist[$c]:-0} + 1 ))
  if (( SECONDS >= next_report )); then
    printf '%ss:' "$((DURATION - (end - SECONDS)))"; for k in "${!hist[@]}"; do printf ' %s=%s' "$k" "${hist[$k]}"; done; echo
    next_report=$((SECONDS + 30))
  fi
  sleep "$(python3 -c "print(1/$RPS)")"
done
printf 'total:'; for k in "${!hist[@]}"; do printf ' %s=%s' "$k" "${hist[$k]}"; done; echo
