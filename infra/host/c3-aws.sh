#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh c3-aws.sh <step>).
#  C3, AWS auth: a long-lived key against a role.
#
#    laptop     the laptop (a labelled Lambda, us-west-2) uses the imaging key,
#               read from the credentials file on this host
#    status     what the imaging export is using right now, and its key's kind
#    ci-outsider the same stand-in uses the CI pipeline's key, from Parameter Store,
#               against the portal bucket: what anyone holding that key can do
#
#  No key is ever printed: only its kind, its first four characters.
# ---------------------------------------------------------------------------
set -euo pipefail
SECRETS=/opt/medcare-week/secrets
FILE=/opt/medcare-week/monday/imaging/credentials

laptop() {
  local id secret req out
  id="$(sed -n 's/^aws_access_key_id = //p' "$FILE")"
  secret="$(sed -n 's/^aws_secret_access_key = //p' "$FILE")"
  req="$(umask 077; mktemp -p "$SECRETS")"; out="$(umask 077; mktemp -p "$SECRETS")"
  trap 'rm -f "$req" "$out"' RETURN
  jq -n --arg i "$id" --arg s "$secret" '{aws_access_key_id: $i, aws_secret_access_key: $s}' > "$req"
  aws lambda invoke --region us-west-2 --function-name medcare-week-laptop \
    --cli-binary-format raw-in-base64-out --payload "fileb://$req" "$out" >/dev/null
  jq -r '"laptop (demo stand-in, Lambda, \(.from_region)), key kind \(.key_kind)",
    (if .worked then "  AWS says this is \(.identity)\n  IT WORKS: wrote \(.wrote)"
     else "  REFUSED: \(.refused // .error)" end)' "$out"
}

ci_outsider() {
  local key account req out
  key="$(aws ssm get-parameter --region us-east-1 --name /medcare-week/monday/aws-key/ci --with-decryption --query Parameter.Value --output text)"
  account="$(aws sts get-caller-identity --query Account --output text)"
  req="$(umask 077; mktemp -p "$SECRETS")"; out="$(umask 077; mktemp -p "$SECRETS")"
  trap 'rm -f "$req" "$out"' RETURN
  jq --arg b "medcare-week-portal-$account" '{aws_access_key_id, aws_secret_access_key, bucket: $b}' <<<"$key" > "$req"
  unset key
  aws lambda invoke --region us-west-2 --function-name medcare-week-laptop \
    --cli-binary-format raw-in-base64-out --payload "fileb://$req" "$out" >/dev/null
  jq -r '"outsider (demo stand-in, Lambda, \(.from_region)), the CI key, kind \(.key_kind)",
    (if .worked then "  AWS says this is \(.identity)\n  IT WORKS: wrote \(.wrote)"
     else "  REFUSED: \(.refused // .error)" end)' "$out"
}

case "${1:-}" in
  laptop) laptop ;;
  ci-outsider) ci_outsider ;;
  status) curl -s -m 3 http://127.0.0.1:9104/status | jq -c '{workload, credential_source, aws_key_kind, ok, failed, last_error: (.last_error // "" | .[0:80])}' ;;
  *) sed -n '3,13p' "$0"; exit 2 ;;
esac
