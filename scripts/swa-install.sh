#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Install the SWA server and agent on the Linux host's k3s, from here,
#  through SSM. No SSH.
#
#  Needs: the host running (make start), the SWA artifacts in the demo bucket
#  under artifacts/swa/<version>/, and the server registered with the tenant
#  (make swa-register, which saves .demo-state/swa-authn-id).
# ---------------------------------------------------------------------------
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
set -a; source "$ROOT/config.env"; set +a
export AWS_PROFILE AWS_REGION AWS_PAGER=""

SWA_VERSION="${SWA_VERSION:-v1.2.2}"
TRUST_DOMAIN="medcare.health" CLUSTER_KEY="medcare-k3s" NODE_GROUP="cloud"
BUCKET="${PROJECT}-${EXPECTED_ACCOUNT}"
AUTHN_ID="$(cat "$ROOT/.demo-state/swa-authn-id" 2>/dev/null)" \
  || { echo "no .demo-state/swa-authn-id; run: make swa-register" >&2; exit 1; }

ID="$(aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=$PROJECT" "Name=tag:Role,Values=linux" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)"
[[ "$ID" != "None" ]] || { echo "the Linux host is not running; run: make start" >&2; exit 1; }

# The host script travels through the bucket: SSM parameters are not a
# comfortable place for a 100-line script.
aws s3 cp --only-show-errors "$ROOT/infra/swa/host-install.sh" "s3://$BUCKET/artifacts/swa/host-install.sh"

CID="$(aws ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
  --timeout-seconds 900 --comment "medcare-week: install SWA $SWA_VERSION" \
  --parameters "commands=[\"aws s3 cp --only-show-errors s3://$BUCKET/artifacts/swa/host-install.sh /tmp/swa-host-install.sh && bash /tmp/swa-host-install.sh $BUCKET $SWA_VERSION $AUTHN_ID $TENANT_SUBDOMAIN $TRUST_DOMAIN $CLUSTER_KEY $NODE_GROUP\"]" \
  --query Command.CommandId --output text)"
echo "SSM command $CID on $ID; waiting (up to 15 minutes)..."

while :; do
  STATUS="$(aws ssm get-command-invocation --command-id "$CID" --instance-id "$ID" --query Status --output text 2>/dev/null || echo Pending)"
  case "$STATUS" in Pending|InProgress|Delayed) sleep 10 ;; *) break ;; esac
done
aws ssm get-command-invocation --command-id "$CID" --instance-id "$ID" \
  --query '[StandardOutputContent, StandardErrorContent]' --output text
echo "status: $STATUS"
[[ "$STATUS" == "Success" ]]
