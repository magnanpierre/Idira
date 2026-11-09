#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh workloads-up.sh).
#  Builds the workload image and starts the data centre's workloads in their
#  Monday state. Idempotent. Needs datacentre-up.sh to have run first.
#
#    workloads-up.sh [IDIRA_SECRETS_MANAGER_URL=...] [<NAME>_CREDENTIAL_SOURCE=idira ...]
#
#  Each <NAME>_CREDENTIAL_SOURCE=idira switches that workload to Friday; any
#  workload not named runs Monday, so running it with no arguments resets.
#
#  Monday files, written here from the host's generated secrets:
#    monday/hl7/config.ini           svc_hl7, the HL7 bridge's copy
#    monday/pharmacy/config.ini      svc_hl7 again, the pharmacy's own copy
#    monday/claims/submit-claims.env the clearinghouse key, pasted in
#    clearinghouse/api-key           the key the clearinghouse accepts
#  The two svc_hl7 copies are written once and never refreshed: after a
#  password change only someone editing them by hand fixes them, which is
#  Wednesday.
# ---------------------------------------------------------------------------
set -euo pipefail
REPO=/opt/medcare-week/repo
SECRETS=/opt/medcare-week/secrets
M=/opt/medcare-week/monday

for arg in "$@"; do  # only these settings, nothing else, reach compose
  if [[ "$arg" == "DUAL_ACCOUNTS=off" ]]; then
    # hl7 and pharmacy use one account each: a rotation then shows its sync
    # gap (failures, about a minute, then recovery) instead of a failover.
    export DUAL_ACCOUNTS_HL7="" DUAL_ACCOUNTS_PHARM=""; continue
  fi
  [[ "$arg" =~ ^(IDIRA_SECRETS_MANAGER_URL|[A-Z][A-Z0-9]*_CREDENTIAL_SOURCE)=[A-Za-z0-9:/._-]*$ ]] \
    || { echo "workloads-up.sh: refusing argument: $arg" >&2; exit 2; }
  export "$arg"
done

secret() { cat "$SECRETS/$1"; }
write_once() {  # write_once <path> <mode>: stdin to path, only if it does not exist
  [[ -e "$1" ]] && { cat >/dev/null; return; }
  install -d -m 0755 "$(dirname "$1")"
  (umask 022; cat > "$1"); chmod "$2" "$1"
}

hl7_config() {
  cat <<EOF
# HL7 interface engine -> EHR. Written by P. Natarajan, 2019.
# Do not change without telling integrations.
[database]
host = ehr-postgres
port = 5432
dbname = ehr
user = svc_hl7
password = $(secret pg-svc_hl7)
EOF
}
# 0644 and owned by root, readable by the containers' user: a config file a
# person dropped on a server, as it is found in real estates.
hl7_config | write_once "$M/hl7/config.ini" 0644
hl7_config | sed 's/HL7 interface engine -> EHR/Pharmacy dispensing sync, copied from the HL7 bridge/' \
  | write_once "$M/pharmacy/config.ini" 0644
printf '# submit-claims: nightly claims upload\nCLEARINGHOUSE_API_KEY=%s\n' "$(secret clearinghouse-api-key)" \
  | write_once "$M/claims/submit-claims.env" 0644
install -d -m 0755 /opt/medcare-week/clearinghouse
secret clearinghouse-api-key | write_once /opt/medcare-week/clearinghouse/api-key 0644

# The imaging export's AWS credentials file: Monday's imaging key, as Priya
# copied it from her laptop (the env stack made the key; Parameter Store
# holds it).
TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
IDENTITY="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/dynamic/instance-identity/document)"
export AWS_REGION="$(jq -r .region <<<"$IDENTITY")"
export AWS_ACCOUNT_ID="$(jq -r .accountId <<<"$IDENTITY")"
export RESEARCH_BUCKET="medcare-week-research-$AWS_ACCOUNT_ID"
KEY="$(aws ssm get-parameter --name /medcare-week/monday/aws-key/imaging --with-decryption --query Parameter.Value --output text)"
printf '# copied from P. Natarajan'"'"'s laptop, ~/.aws/credentials\n[default]\naws_access_key_id = %s\naws_secret_access_key = %s\n' \
  "$(jq -r .aws_access_key_id <<<"$KEY")" "$(jq -r .aws_secret_access_key <<<"$KEY")" \
  | write_once "$M/imaging/credentials" 0644

echo "== image"
docker build -q -t medcare-workload:dev "$REPO/apps/workloads"

echo "== workloads"
TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
export HOST_PRIVATE_IP="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/local-ipv4)"
# The vault's account names hold the host's address. Already empty after DUAL_ACCOUNTS=off.
export DUAL_ACCOUNTS_HL7="${DUAL_ACCOUNTS_HL7-data/vault/MedCare-EHR-HL7/Database-PostgreSQL-$HOST_PRIVATE_IP-ehr_hl7_b}"
export DUAL_ACCOUNTS_PHARM="${DUAL_ACCOUNTS_PHARM-data/vault/MedCare-EHR-Pharmacy/Database-PostgreSQL-$HOST_PRIVATE_IP-ehr_pharm_b}"
docker compose -f "$REPO/datacentre/workloads.yml" up -d --remove-orphans 2>&1 | grep -vE "^\s*$" | tail -8

sleep 25
echo "== status after 25 s"
for p in 9101 9102 9103 9104; do
  curl -s "http://127.0.0.1:$p/status" | jq -c '{workload, credential_source, ok, failed, last_error, db_user}'
done
curl -s http://127.0.0.1:9180/calls | jq -c '{valid_key, calls: (.calls | length), last: .calls[0]}'
