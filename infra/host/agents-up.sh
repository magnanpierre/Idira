#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh agents-up.sh <model-id> [<url>]).
#  Starts the MCP server and the prior-auth agent on k3s, then asks the agent
#  one question as a scheduler. Idempotent.
#
#  With a Secrets Manager URL as the second argument, both run with no stored
#  credential (infra/k8s/agents/agents-friday.yaml) and their Monday Secrets are
#  deleted. Without it, Monday: the Secrets are recreated.
# ---------------------------------------------------------------------------
set -euo pipefail
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
REPO=/opt/medcare-week/repo
MODEL_ID="${1:-us.anthropic.claude-sonnet-4-6}"
IDIRA_URL="${2:-}"
[[ -z "$IDIRA_URL" || "$IDIRA_URL" =~ ^https://[a-z0-9.-]+/api$ ]] || { echo "agents-up.sh: refusing URL: $IDIRA_URL" >&2; exit 2; }
TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
export AWS_REGION="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/dynamic/instance-identity/document | jq -r .region)"
param() { aws ssm get-parameter --name "/medcare-week/monday/$1" --with-decryption --query Parameter.Value --output text; }

# The key flow's one static API key: the agent page's config holds it, and the MCP
# server holds only its hash. Never on a command line.
CHAT=/opt/medcare-week/chat
id -g medcare-chat >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin medcare-chat
install -d -m 0750 -o root -g medcare-chat "$CHAT"
[[ -s "$CHAT/mcp-api-key" ]] || (umask 027; openssl rand -hex 24 > "$CHAT/mcp-api-key"; chgrp medcare-chat "$CHAT/mcp-api-key")
KEY_HASH="$(tr -d '\n' < "$CHAT/mcp-api-key" | sha256sum | cut -d' ' -f1)"

echo "== image into k3s"
docker build -q -t medcare-workload:dev "$REPO/apps/workloads" >/dev/null
docker save medcare-workload:dev | k3s ctr images import - >/dev/null

echo "== settings and Monday's secrets"
kubectl apply -f "$REPO/infra/k8s/agents/agents.yaml" >/dev/null   # namespace first
if [[ -z "$IDIRA_URL" ]]; then
  # The reminders agent exists only with Idira: today has no such agent. make reminders-agent brings it back.
  kubectl delete -f "$REPO/infra/k8s/agents/reminders.yaml" --ignore-not-found >/dev/null
  kubectl -n agents delete cronjob -l app=reminders-schedule --ignore-not-found >/dev/null
  rm -f "$CHAT/reminders-agent-address"
  kubectl -n agents create secret generic mcp-fhir --from-literal=client-secret="$(param fhir-client-secret)" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  KEY="$(param aws-key/agent)"
  kubectl -n agents create secret generic agent-aws \
    --from-literal=aws_access_key_id="$(jq -r .aws_access_key_id <<<"$KEY")" \
    --from-literal=aws_secret_access_key="$(jq -r .aws_secret_access_key <<<"$KEY")" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "  mcp-fhir, agent-aws"
fi
kubectl -n agents create configmap agent --from-literal=model-id="$MODEL_ID" --from-literal=secretsmanager-url="$IDIRA_URL" --from-literal=mcp-key-sha256="$KEY_HASH" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
echo "  model $MODEL_ID"

echo "== workloads"
kubectl apply -f "$REPO/infra/k8s/agents/agents.yaml" >/dev/null
if [[ -n "$IDIRA_URL" ]]; then
  kubectl apply -f "$REPO/infra/k8s/agents/agents-friday.yaml" >/dev/null
  kubectl -n agents delete secret mcp-fhir agent-aws --ignore-not-found >/dev/null
  echo "  no stored credential; Secrets mcp-fhir, agent-aws deleted"
fi
kubectl -n agents rollout restart deploy/mcp-server deploy/prior-auth-agent >/dev/null
kubectl -n agents rollout status deploy/mcp-server --timeout=3m
kubectl -n agents rollout status deploy/prior-auth-agent --timeout=3m

MCP="http://$(kubectl -n agents get svc mcp-server -o jsonpath='{.spec.clusterIP}'):8080/mcp"
echo "== MCP tools"
key_header() { printf 'header = "X-API-Key: %s"\n' "$(tr -d '\n' < "$CHAT/mcp-api-key")"; }
key_header | curl -s -K - -X POST "$MCP" -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' \
  | jq -r '.result.tools[].name' | tr '\n' ' '; echo
echo "  with no key: HTTP $(curl -s -o /dev/null -w '%{http_code}' -X POST "$MCP" -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}') (want 401)"

echo "== a SCHEDULER asks the agent for clinical data"
AGENT="http://$(kubectl -n agents get svc prior-auth-agent -o jsonpath='{.spec.clusterIP}'):8080/ask"
jq -n --rawfile k "$CHAT/mcp-api-key" '{asked_by: "a.novak (scheduler)", flow: "key", mcp_key: ($k | rtrimstr("\n")),
    question: "Pick the first patient in the list and tell me their current medications."}' \
  | curl -s -m 120 -X POST "$AGENT" -H 'Content-Type: application/json' --data-binary @- \
  | jq '{asked_by, tools: [.tool_calls[] | {tool, outcome}], answer: (.answer // .error | .[0:400])}'
