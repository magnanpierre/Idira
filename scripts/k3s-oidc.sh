#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Read k3s's service-account token issuer and public keys from the Linux
#  host, through SSM, into .demo-state/k3s-oidc.json. The SWA server
#  registration needs them: the tenant cannot reach k3s's own key endpoint.
#
#  Run again after any k3s reinstall (Unpack after Pack): the keys change.
# ---------------------------------------------------------------------------
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
set -a; source "$ROOT/config.env"; set +a
export AWS_PROFILE AWS_REGION AWS_PAGER=""

ID="$(aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=$PROJECT" "Name=tag:Role,Values=linux" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)"
[[ "$ID" != "None" ]] || { echo "the Linux host is not running" >&2; exit 1; }

CID="$(aws ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
  --parameters 'commands=["echo \"{\\\"issuer\\\": $(k3s kubectl get --raw /.well-known/openid-configuration | jq .issuer), \\\"jwks\\\": $(k3s kubectl get --raw /openid/v1/jwks)}\""]' \
  --query Command.CommandId --output text)"
aws ssm wait command-executed --command-id "$CID" --instance-id "$ID"

mkdir -p "$ROOT/.demo-state" && chmod 700 "$ROOT/.demo-state"
aws ssm get-command-invocation --command-id "$CID" --instance-id "$ID" \
  --query StandardOutputContent --output text | jq . > "$ROOT/.demo-state/k3s-oidc.json"
jq '{issuer, keys: [.jwks.keys[] | {kid, kty, alg}]}' "$ROOT/.demo-state/k3s-oidc.json"
