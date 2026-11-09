#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh sends it through SSM).
#  Brings up the "data centre": the EHR database and HashiCorp Vault.
#
#    datacentre-up.sh          full bring-up (idempotent)
#    datacentre-up.sh discovery  only what Secrets Hub needs in Vault (make vault-discovery)
#    datacentre-up.sh seed     re-seed Vault only (run at every boot by the
#                              medcare-datacentre systemd unit: dev-mode Vault
#                              keeps nothing across a restart)
#
#  Credentials are generated HERE, once, into /opt/medcare-week/secrets
#  (root only), and never leave the host. That is the Monday state on
#  purpose: the "data centre" holds its passwords in files.
# ---------------------------------------------------------------------------
set -euo pipefail
REPO=/opt/medcare-week/repo
SECRETS=/opt/medcare-week/secrets
DC="$REPO/datacentre"
# VAULT_NAME and IDENTITY_TENANT_ID, written by scripts/host-run.sh.
source "$REPO/infra/host/site.env"

install -d -m 0700 "$SECRETS"
secret() {  # secret <name>: print the named secret, creating it on first use
  local f="$SECRETS/$1"
  [[ -s "$f" ]] || (umask 077; openssl rand -hex 16 > "$f")
  cat "$f"
}

# What Secrets Hub needs in Vault. Dev-mode Vault is in memory, so this runs at every boot.
# Secrets Hub holds no credential for Vault: it presents a JWT from the tenant to this auth
# backend. The subject, audience, path and TTL are from CyberArk's documented setup.
# audience_url must equal the address in the store, character for character.
vault_discovery() {
  local token issuer=https://$IDENTITY_TENANT_ID.id.cyberark.cloud/Secrets_Hub_OAuth2_server_application/
  token="$(secret vault-root-token)"
  vexec() { docker exec -i -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN="$token" vault vault "$@"; }
  # Held in a variable: grep -q ends the pipe early, and pipefail would read that as "missing".
  local mounts auths
  mounts="$(vexec secrets list -format=json </dev/null)"
  grep -q '"medcare/"' <<<"$mounts" || vexec secrets enable -path=medcare kv-v2 </dev/null >/dev/null
  # Older integrations nobody has inventoried: what a scan is for. Synthetic, generated here.
  while read -r path owner; do
    # </dev/null: vexec's -i would otherwise read the rest of this list.
    vexec kv get "medcare/$path" </dev/null >/dev/null 2>&1 || vexec kv put "medcare/$path" value="$(openssl rand -hex 20)" </dev/null >/dev/null
    # In the metadata: the status page shows the owner without anything reading the secret.
    vexec kv metadata put -custom-metadata=owner="$owner" "medcare/$path" </dev/null >/dev/null
  done <<'SEEDS'
lab/lis-interface infrastructure
imaging/pacs-service-account infrastructure
pharmacy/wholesaler-edi pharmacy-it
facilities/hvac-bms-admin facilities
legacy/fax-gateway it-operations
billing/clearinghouse revenue-cycle
SEEDS
  vexec policy write SecretsHubHashiVaultRolePolicy - >/dev/null <<'POLICY'
path "medcare/data/*"     { capabilities = ["read", "list", "create", "update", "patch", "delete"] }
path "medcare/metadata/*" { capabilities = ["read", "list", "create", "update", "patch", "delete"] }
path "medcare/delete/*"   { capabilities = ["create", "update"] }
path "medcare/undelete/*" { capabilities = ["create", "update"] }
path "medcare/destroy/*"  { capabilities = ["create", "update"] }
path "medcare/subkeys/*"  { capabilities = ["read"] }
path "sys/mounts/medcare/*" { capabilities = ["read"] }
POLICY
  auths="$(vexec auth list -format=json </dev/null)"
  grep -q '"secrets_hub_jwt_path/"' <<<"$auths" || vexec auth enable -path=secrets_hub_jwt_path jwt </dev/null >/dev/null
  vexec write auth/secrets_hub_jwt_path/config oidc_discovery_url="$issuer" bound_issuer="$issuer" >/dev/null
  vexec write auth/secrets_hub_jwt_path/role/SecretsHubHashiVaultRole - >/dev/null <<ROLE
{"role_type": "jwt", "user_claim": "sub", "bound_audiences": ["SecretsHub"],
 "token_policies": ["SecretsHubHashiVaultRolePolicy"], "token_ttl": 900,
 "bound_claims": {"sub": ["SECRETS_HUB_HASHI_IDENTITY_APPLICATION_USER"], "audience_url": "https://$VAULT_NAME"}}
ROLE
  echo "vault ready for Secrets Hub: https://$VAULT_NAME, mount medcare"
}

seed_vault() {
  local token; token="$(secret vault-root-token)"
  for i in $(seq 1 30); do
    docker exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN="$token" vault vault status >/dev/null 2>&1 && break
    sleep 2
  done
  vexec() { docker exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN="$token" vault vault "$@"; }
  local mounts
  mounts="$(vexec secrets list -format=json)"
  grep -q '"medcare/"' <<<"$mounts" || vexec secrets enable -path=medcare kv-v2 >/dev/null
  # Monday: the clearinghouse partner key lives in Vault (and, later, in a
  # copy pasted into the claims job's script). Synthetic value, generated here.
  vexec kv put medcare/billing/clearinghouse api_key="$(secret clearinghouse-api-key)" partner="ClearPath Claims (synthetic)" >/dev/null
  echo "vault seeded: medcare/billing/clearinghouse"
  vault_discovery
}

if [[ "${1:-}" == "seed" ]]; then seed_vault; exit 0; fi
if [[ "${1:-}" == "discovery" ]]; then VAULT_NAME="${2:?}" vault_discovery; exit 0; fi

# --- compose -----------------------------------------------------------------
TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
PRIVATE_IP="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/local-ipv4)"
export AWS_REGION="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/region)"
(umask 077; cat > "$DC/.env" <<EOF
HOST_PRIVATE_IP=$PRIVATE_IP
POSTGRES_SUPERUSER_PASSWORD=$(secret postgres-superuser)
VAULT_ROOT_TOKEN=$(secret vault-root-token)
EOF
)
docker compose -f "$DC/compose.yml" --env-file "$DC/.env" up -d

for i in $(seq 1 60); do
  [[ "$(docker inspect -f '{{.State.Health.Status}}' ehr-postgres)" == "healthy" ]] && break
  sleep 2
done
echo "ehr-postgres: $(docker inspect -f '{{.State.Health.Status}}' ehr-postgres) on $PRIVATE_IP:5432"

# --- roles (idempotent) -----------------------------------------------------
# ehr_admin   CPM's reconcile account later; CREATEROLE so it can reset others.
# svc_hl7     Monday's shared integration account: the HL7 bridge AND the
#             pharmacy sync both use it. The Wednesday outage comes from this.
psql_su() { docker exec -i -e PGPASSWORD="$(secret postgres-superuser)" ehr-postgres psql -h 127.0.0.1 -U postgres -d ehr -v ON_ERROR_STOP=1 -q "$@"; }
role() {  # role <name> <options>
  psql_su <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$1') THEN
    CREATE ROLE $1 LOGIN $2 PASSWORD '$(secret "pg-$1")';
  END IF;
END \$\$;
SQL
}
role ehr_admin "CREATEROLE"
role svc_hl7 ""
psql_su <<'SQL'
GRANT USAGE ON SCHEMA public TO svc_hl7;
GRANT SELECT ON patients TO svc_hl7;
GRANT SELECT, INSERT ON lab_results TO svc_hl7;
GRANT USAGE ON SEQUENCE lab_results_result_id_seq TO svc_hl7;
GRANT SELECT, UPDATE ON medication_orders TO svc_hl7;
SQL
echo "roles: $(psql_su -At -c "SELECT string_agg(rolname, ', ' ORDER BY rolname) FROM pg_roles WHERE rolname IN ('ehr_admin','svc_hl7')")"

# Password authentication must actually be enforced, or a rotation would look
# like it changed nothing: check that a wrong password is refused over TCP.
if docker exec -e PGPASSWORD=wrong ehr-postgres psql -h 127.0.0.1 -U svc_hl7 -d ehr -c 'select 1' >/dev/null 2>&1; then
  echo "FAIL: a wrong password was accepted" >&2; exit 1
fi
echo "check: wrong password refused"

# --- vault -------------------------------------------------------------------
seed_vault

# --- record the clearinghouse key for Friday ---------------------------------
# The env stack owns /medcare-week/monday/clearinghouse-api-key but not its
# value: this host generated the key, so it records it, and
# tenant/secretsmanager.py loads it into Secrets Manager from there. The value
# goes to the CLI in a root-only file, never on a command line (the CLI cannot
# read file:///dev/stdin from a pipe); written only when changed.
PARAM=/medcare-week/monday/clearinghouse-api-key
if [[ "$(aws ssm get-parameter --name "$PARAM" --with-decryption --query Parameter.Value --output text)" != "$(secret clearinghouse-api-key)" ]]; then
  REQ="$(umask 077; mktemp -p "$SECRETS")"
  jq -n --arg n "$PARAM" --arg v "$(secret clearinghouse-api-key)" \
    '{Name: $n, Value: $v, Type: "SecureString", Overwrite: true}' > "$REQ"
  aws ssm put-parameter --cli-input-json "file://$REQ" >/dev/null || { rm -f "$REQ"; exit 1; }
  rm -f "$REQ"
  echo "parameter: $PARAM recorded"
else
  echo "parameter: $PARAM already current"
fi

# --- re-seed Vault at every boot ---------------------------------------------
cat > /etc/systemd/system/medcare-datacentre.service <<EOF
[Unit]
Description=MedCare week: re-seed dev-mode Vault after a start
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=/bin/bash $REPO/infra/host/datacentre-up.sh seed

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable medcare-datacentre.service >/dev/null 2>&1
echo "boot re-seed: enabled"
docker ps --format '{{.Names}}\t{{.Status}}' | grep -E 'ehr-postgres|vault'
