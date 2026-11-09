#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Run a script from infra/host/ ON the Linux host, through SSM. No SSH.
#
#    scripts/host-run.sh <script> [args...]     e.g. host-run.sh datacentre-up.sh
#
#  It packs the deployable parts of this repository (datacentre/, infra/host/,
#  infra/k8s/), puts the bundle in the demo bucket, has the host unpack it to
#  /opt/medcare-week/repo, then runs the script there as root and prints its
#  output. Exits non-zero if the script fails.
# ---------------------------------------------------------------------------
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
set -a; source "$ROOT/config.env"; set +a
export AWS_PROFILE AWS_REGION AWS_PAGER=""

SCRIPT="${1:?usage: host-run.sh <script in infra/host> [args...]}"; shift
[[ -f "$ROOT/infra/host/$SCRIPT" ]] || { echo "no infra/host/$SCRIPT" >&2; exit 1; }
BUCKET="${PROJECT}-${EXPECTED_ACCOUNT}"
KEY="artifacts/repo/bundle.tgz"

ID="$(aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=$PROJECT" "Name=tag:Role,Values=linux" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)"
[[ "$ID" != "None" ]] || { echo "the Linux host is not running; run: make start" >&2; exit 1; }

# The settings the host needs outside a make run: the boot unit re-seeds Vault with no arguments.
printf 'VAULT_NAME=%q\nIDENTITY_TENANT_ID=%q\n' "$VAULT_NAME" "$IDENTITY_TENANT_ID" > "$ROOT/infra/host/site.env"

BUNDLE="$(mktemp -t medcare-bundle).tgz"; trap 'rm -f "$BUNDLE"' EXIT
COPYFILE_DISABLE=1 tar --no-xattrs -czf "$BUNDLE" -C "$ROOT" --exclude=".env" --exclude="__pycache__" datacentre infra/host infra/k8s apps/workloads apps/status apps/chat
aws s3 cp --only-show-errors "$BUNDLE" "s3://$BUCKET/$KEY"

ARGS="$(printf ' %q' "$@")"
CMD="set -e; rm -rf /opt/medcare-week/repo.new && mkdir -p /opt/medcare-week/repo.new && aws s3 cp --only-show-errors s3://$BUCKET/$KEY - | tar -xz -C /opt/medcare-week/repo.new && for d in datacentre infra apps; do rm -rf /opt/medcare-week/repo/\$d; done && mkdir -p /opt/medcare-week/repo && cp -a /opt/medcare-week/repo.new/. /opt/medcare-week/repo/ && rm -rf /opt/medcare-week/repo.new && bash /opt/medcare-week/repo/infra/host/$SCRIPT$ARGS"
CID="$(aws ssm send-command --instance-ids "$ID" --document-name AWS-RunShellScript \
  --timeout-seconds 1800 --comment "medcare-week: $SCRIPT" \
  --parameters "$(jq -cn --arg c "$CMD" '{commands: [$c]}')" \
  --query Command.CommandId --output text)"
echo "running $SCRIPT on $ID (SSM $CID)..."

while :; do
  STATUS="$(aws ssm get-command-invocation --command-id "$CID" --instance-id "$ID" --query Status --output text 2>/dev/null || echo Pending)"
  case "$STATUS" in Pending|InProgress|Delayed) sleep 5 ;; *) break ;; esac
done
aws ssm get-command-invocation --command-id "$CID" --instance-id "$ID" \
  --query '[StandardOutputContent, StandardErrorContent]' --output text
echo "status: $STATUS"
[[ "$STATUS" == "Success" ]]
