#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh reminders-up.sh <broker-url>).
#  Starts MedCare's reminders agent and its schedule on k3s. Idempotent, and it
#  restarts nothing else. It needs `make agents FRIDAY=agents`, for the image's
#  settings, and the tenant steps in runbook/C5-autonomous.md.
#
#    run       wake the agent now, and show what it did
#    evidence  the job history, and what reached the MCP server
# ---------------------------------------------------------------------------
set -euo pipefail
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
REPO=/opt/medcare-week/repo

case "${1:-}" in
  run)
    NAME="reminders-now-$(date -u +%H%M%S)"
    kubectl -n agents create job "$NAME" --from=cronjob/reminders-every45-a >/dev/null
    kubectl -n agents wait --for=condition=complete --timeout=280s "job/$NAME" || { echo "the job did not complete" >&2; kubectl -n agents logs "job/$NAME" --tail=20 >&2 || true; exit 1; }
    kubectl -n agents logs "job/$NAME" ;;
  evidence)
    echo "== who started what (reminders-now-* by hand; reminders-every45-* by the schedule)"
    kubectl -n agents get jobs --no-headers | grep -E '^reminders' || echo "  none yet"
    echo "== the agent's runs"
    kubectl -n agents logs deploy/reminders-agent --tail=200 | grep '"ran"' | tail -5 | cut -c1-400 || true
    echo "== what reached the MCP server, last hour"
    kubectl -n agents logs deploy/mcp-server --since=1h | jq -r 'select(.msg == "tool") | .tool' | sort | uniq -c
    echo "== credentials in the agent's pod spec (want none)"
    kubectl -n agents get deploy reminders-agent -o json | jq -c '[.spec.template.spec.containers[].env[]? | select(.valueFrom.secretKeyRef)] , [.spec.template.spec.volumes[]? | select(.secret)]' ;;
  https://*)
    BROKER="$1"
    echo "== image into k3s"
    docker build -q -t medcare-workload:dev "$REPO/apps/workloads" >/dev/null
    docker save medcare-workload:dev | k3s ctr images import - >/dev/null
    echo "== the agent and its schedule"
    kubectl -n agents create configmap reminders --from-literal=broker-url="$BROKER" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
    kubectl apply -f "$REPO/infra/k8s/agents/reminders.yaml" >/dev/null
    kubectl -n agents rollout restart deploy/reminders-agent >/dev/null
    kubectl -n agents rollout status deploy/reminders-agent --timeout=3m
    # The agent page's backend reaches it here. Not in services.json: `make status-page` rewrites that.
    (umask 027; kubectl -n agents get svc reminders-agent -o jsonpath='{.spec.clusterIP}' > /opt/medcare-week/chat/reminders-agent-address)
    chgrp medcare-chat /opt/medcare-week/chat/reminders-agent-address
    echo "== the schedule: every 45 minutes"
    kubectl -n agents delete cronjob reminders-schedule --ignore-not-found >/dev/null
    while read -r name schedule; do
      sed -e "s/NAME_HERE/reminders-every45-$name/" -e "s|SCHEDULE_HERE|$schedule|" "$REPO/infra/k8s/agents/reminders-schedule.yaml" | kubectl apply -f - >/dev/null
    done <<'SCHEDULES'
a 0 */3 * * *
b 45 */3 * * *
c 30 1-22/3 * * *
d 15 2-23/3 * * *
SCHEDULES
    kubectl -n agents get cronjob -l app=reminders-schedule --no-headers ;;
  *) sed -n 3,9p "$0"; exit 2 ;;
esac
