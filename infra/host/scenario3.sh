#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh scenario3.sh <step>).
#  Scenario 3, Wednesday: rotate it without breaking the pharmacy.
#
#    prepare            the per-workload accounts on the EHR database, and
#                       ehr_admin's password recorded for the vault
#    hash <role>...     a fingerprint of each role's stored password hash, to
#                       prove a rotation happened without anyone seeing a value
#    monday-rotate      WITHOUT Idira: the CISO's order, done by hand. svc_hl7 gets
#                       a new password in PostgreSQL and in the HL7 bridge's
#                       config file. The pharmacy sync's copy is missed: it
#                       turns red and stays red.
#    monday-reset       Wednesday morning: both copies of svc_hl7's file match
#                       the database again
#    status             the panels: each workload's ok/failed and account, each
#                       EHR account's hash (make s3-status adds the AWS copies)
#    admin-password     give ehr_admin a password the vault's PostgreSQL platform
#                       accepts (2+ upper, 2+ lower, 1+ digit; letters and digits
#                       only), set it in PostgreSQL and record it. Once onboarded,
#                       the vault rotates it and this copy is dead.
#
#  The accounts the vault will own:
#    ehr_admin          the reconcile account (CREATEROLE), host-generated;
#                       recorded in /medcare-week/monday/ehr-admin, then onboarded
#    ehr_hl7_a/b        the HL7 bridge's dual pair      } same grants as svc_hl7,
#    ehr_pharm_a/b      the pharmacy sync's dual pair   } which they replace
#    ehr_tele_a/b       telehealth's dual pair (svc_tele's grants)
#  Each starts with a random password that is written nowhere: the vault
#  learns them by reconciling with ehr_admin, so no person ever knows one.
# ---------------------------------------------------------------------------
set -euo pipefail
SECRETS=/opt/medcare-week/secrets
PARAM=/medcare-week/monday/ehr-admin

TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
export AWS_REGION="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/region)"
PRIVATE_IP="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/local-ipv4)"

secret() { cat "$SECRETS/$1"; }
psql_su() { docker exec -i -e PGPASSWORD="$(secret postgres-superuser)" ehr-postgres psql -h 127.0.0.1 -U postgres -d ehr -v ON_ERROR_STOP=1 -q "$@"; }

account() {  # account <role> <grants-like>: create with a throwaway password, copy grants
  local pw; pw="$(openssl rand -hex 24)"
  psql_su <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$1') THEN
    CREATE ROLE $1 LOGIN PASSWORD '$pw';
  END IF;
END \$\$;
GRANT $2 TO $1;
-- PostgreSQL 16: CREATEROLE alone may no longer change a role it did not
-- create. ADMIN OPTION lets ehr_admin reset this password (reconcile);
-- INHERIT FALSE, SET FALSE: it gains none of the role's data access.
GRANT $1 TO ehr_admin WITH ADMIN OPTION, INHERIT FALSE, SET FALSE;
SQL
  unset pw
}

prepare() {
  # Group roles carry the grants, so a pair member inherits exactly what the
  # shared account had and rotation never touches privileges.
  psql_su <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ehr_integration') THEN CREATE ROLE ehr_integration NOLOGIN; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ehr_telehealth') THEN CREATE ROLE ehr_telehealth NOLOGIN; END IF;
END $$;
GRANT USAGE ON SCHEMA public TO ehr_integration, ehr_telehealth;
GRANT SELECT ON patients TO ehr_integration;
GRANT SELECT, INSERT ON lab_results TO ehr_integration;
GRANT USAGE ON SEQUENCE lab_results_result_id_seq TO ehr_integration;
GRANT SELECT, UPDATE ON medication_orders TO ehr_integration;
GRANT SELECT ON patients, medication_orders TO ehr_telehealth;
SQL
  for r in ehr_hl7_a ehr_hl7_b ehr_pharm_a ehr_pharm_b; do account "$r" ehr_integration; done
  for r in ehr_tele_a ehr_tele_b; do account "$r" ehr_telehealth; done
  echo "accounts: $(psql_su -At -c "SELECT string_agg(rolname, ', ' ORDER BY rolname) FROM pg_roles WHERE rolname LIKE 'ehr\_%' AND rolcanlogin")"

  prepare_record
}

prepare_record() {
  # ehr_admin's password, for the vault to own: recorded only when it changed,
  # through a root-only file, never on a command line.
  local want; want="$(jq -cn --arg a "$PRIVATE_IP" --arg p "$(secret pg-ehr_admin)" '{address: $a, username: "ehr_admin", password: $p}')"
  if [[ "$(aws ssm get-parameter --name "$PARAM" --with-decryption --query Parameter.Value --output text)" != "$want" ]]; then
    local req; req="$(umask 077; mktemp -p "$SECRETS")"
    jq -n --arg n "$PARAM" --arg v "$want" '{Name: $n, Value: $v, Type: "SecureString", Overwrite: true}' > "$req"
    aws ssm put-parameter --cli-input-json "file://$req" >/dev/null || { rm -f "$req"; exit 1; }
    rm -f "$req"
    echo "recorded $PARAM"
  else
    echo "$PARAM already current"
  fi
}

admin_password() {
  local pw=""
  until [[ "$pw" =~ [A-Z].*[A-Z] && "$pw" =~ [a-z].*[a-z] && "$pw" =~ [0-9] ]]; do
    pw="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-24)"
  done
  (umask 077; printf '%s' "$pw" > "$SECRETS/pg-ehr_admin.new")
  psql_su -c "ALTER ROLE ehr_admin PASSWORD '$pw'" >/dev/null
  mv "$SECRETS/pg-ehr_admin.new" "$SECRETS/pg-ehr_admin"
  unset pw
  echo "ehr_admin: new password set (24 characters, policy-compliant)"
  prepare_record
}

M=/opt/medcare-week/monday

monday_files() {  # rewrite one or both svc_hl7 config files from the host's copy
  for f in "$@"; do
    sed -i "s/^password = .*/password = $(secret pg-svc_hl7)/" "$M/$f/config.ini"
  done
}

monday_rotate() {
  local pw; pw="$(openssl rand -hex 16)"
  (umask 077; printf '%s\n' "$pw" > "$SECRETS/pg-svc_hl7")
  psql_su -c "ALTER ROLE svc_hl7 PASSWORD '$pw'" >/dev/null
  unset pw
  monday_files hl7
  echo "svc_hl7: new password in PostgreSQL and in hl7/config.ini"
  echo "pharmacy/config.ini: NOT updated (the copy nobody remembered)"
}

monday_reset() {
  monday_files hl7 pharmacy
  echo "svc_hl7: both config files match the database again"
}

status() {
  for p in 9101:hl7-bridge 9102:pharmacy-sync; do
    curl -s -m 3 "http://127.0.0.1:${p%%:*}/status" | jq -c --arg w "${p#*:}" '{workload: $w, source: .credential_source, ok, failed, account: .db_user, error: (.last_error // "" | .[0:60])}'
  done
  local ip; ip="$(KUBECONFIG=/etc/rancher/k3s/k3s.yaml kubectl -n telehealth get svc telehealth -o jsonpath='{.spec.clusterIP}')"
  curl -s -m 3 "http://$ip:9100/status" | jq -c '{workload: "telehealth", source: .credential_source, ok, failed, account: .db_user, error: (.last_error // "" | .[0:60])}'
  echo "-- database password hashes"
  hash svc_hl7 ehr_hl7_a ehr_hl7_b ehr_pharm_a ehr_pharm_b ehr_tele_a ehr_tele_b
  # The AWS copies are read from the operator's machine (make s3-status):
  # this host's role may not read them, on purpose.
}

hash() {  # first 12 hex of the SHA-256 of each role's stored SCRAM verifier
  for r in "$@"; do
    [[ "$r" =~ ^[a-z_0-9]+$ ]] || { echo "bad role name: $r" >&2; exit 2; }
    printf '%-12s %s\n' "$r" "$(psql_su -At -c "SELECT encode(sha256(convert_to(coalesce(rolpassword,''),'UTF8')),'hex') FROM pg_authid WHERE rolname = '$r'" | cut -c1-12)"
  done
}

case "${1:-}" in
  prepare) prepare ;;
  hash) shift; hash "$@" ;;
  admin-password) admin_password ;;
  monday-rotate) monday_rotate ;;
  monday-reset) monday_reset ;;
  status) status ;;
  *) sed -n '3,19p' "$0"; exit 2 ;;
esac
