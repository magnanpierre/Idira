#!/usr/bin/env bash
# Runs ON the host: why is a k3s deployment not ready?   host-run.sh diagnose.sh <ns> <app>
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
NS="${1:-clinical}" APP="${2:-hapi}"
kubectl -n "$NS" get pods -l app="$APP" -o wide
POD="$(kubectl -n "$NS" get pods -l app="$APP" -o jsonpath='{.items[0].metadata.name}')"
echo "== state"; kubectl -n "$NS" get pod "$POD" -o jsonpath='{range .status.containerStatuses[*]}{.name}: ready={.ready} restarts={.restartCount} state={.state} last={.lastState}{"\n"}{end}'
echo "== events"; kubectl -n "$NS" get events --field-selector involvedObject.name="$POD" --sort-by=.lastTimestamp | tail -12
echo "== log (last 25)"; kubectl -n "$NS" logs "$POD" --tail=25 2>&1 | cut -c1-240
echo "== memory"; free -m | awk 'NR<=2'
