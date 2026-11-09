#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh cloud-workloads-up.sh).
#  Starts MedCare's cloud workloads on k3s in their Monday state. Idempotent.
#  Needs datacentre-up.sh and workloads-up.sh (it builds the image) first.
#
#    svc_portal  password generated on the host, handed to the portal in a
#                Kubernetes Secret
#    svc_tele    password taken from the AWS Secrets Manager secret the env
#                stack created: telehealth reads it there, so the database
#                role must match it
#    AWS keys    Monday's static keys, read from Parameter Store with the
#                host's role and put in Kubernetes Secrets
#
#    cloud-workloads-up.sh [IDIRA_SECRETS_MANAGER_URL=...] [PORTAL_CREDENTIAL_SOURCE=idira]
#                          [TELEHEALTH_CREDENTIAL_SOURCE=idira]
#
#  PORTAL_CREDENTIAL_SOURCE=idira runs the portal on Friday
#  (infra/k8s/cloud/portal-friday.yaml) and deletes its Monday Secrets.
#  TELEHEALTH_CREDENTIAL_SOURCE=idira does the same for telehealth
#  (telehealth-friday.yaml). With no argument, everything is Monday again (the
#  Secrets are recreated).
#  Either way the host records svc_portal's credential in Parameter Store
#  (/medcare-week/monday/portal-db) for tenant/secretsmanager.py.
# ---------------------------------------------------------------------------
set -euo pipefail
for arg in "$@"; do  # only these settings, nothing else
  if [[ "$arg" == "DUAL_ACCOUNTS=off" ]]; then NO_PAIR=1; continue; fi
  [[ "$arg" =~ ^(IDIRA_SECRETS_MANAGER_URL|PORTAL_CREDENTIAL_SOURCE|TELEHEALTH_CREDENTIAL_SOURCE)=[A-Za-z0-9:/._-]*$ ]] \
    || { echo "cloud-workloads-up.sh: refusing argument: $arg" >&2; exit 2; }
  export "$arg"
done
PORTAL_SOURCE="${PORTAL_CREDENTIAL_SOURCE:-static}"
# Telehealth keeps reading AWS Secrets Manager, unchanged; on Wednesday the
# secret it reads is the PAM account Secrets Hub syncs from the
# MedCare-EHR-Telehealth safe, rotated by the vault, instead of the one a
# person created.
TELE_SOURCE="${TELEHEALTH_CREDENTIAL_SOURCE:-static}"
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
REPO=/opt/medcare-week/repo
SECRETS=/opt/medcare-week/secrets
PROJECT=medcare-week

TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
imds() { curl -s -H "X-aws-ec2-metadata-token: $TOKEN" "http://169.254.169.254/latest/$1"; }
export AWS_REGION="$(imds dynamic/instance-identity/document | jq -r .region)"
ACCOUNT="$(imds dynamic/instance-identity/document | jq -r .accountId)"
PRIVATE_IP="$(imds meta-data/local-ipv4)"
TELE_PAM_SECRET="MedCare-EHR-Telehealth/Database-PostgreSQL-$PRIVATE_IP-ehr_tele_a"
TELE_PAM_PAIR="MedCare-EHR-Telehealth/Database-PostgreSQL-$PRIVATE_IP-ehr_tele_b"
# DUAL_ACCOUNTS=off: telehealth reads one account, so a rotation shows
# Secrets Hub's sync gap (failures, about a minute, then recovery).
[[ -n "${NO_PAIR:-}" ]] && TELE_PAM_PAIR=""
TELE_SECRET="$PROJECT/telehealth/db"

secret() {
  local f="$SECRETS/$1"
  [[ -s "$f" ]] || (umask 077; openssl rand -hex 16 > "$f")
  cat "$f"
}
psql_su() { docker exec -i -e PGPASSWORD="$(secret postgres-superuser)" ehr-postgres psql -h 127.0.0.1 -U postgres -d ehr -v ON_ERROR_STOP=1 -q "$@"; }
ensure_role() {  # ensure_role <name> <password>: create, or set the password if it differs
  psql_su <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$1') THEN
    CREATE ROLE $1 LOGIN PASSWORD '$2';
  END IF;
END \$\$;
SQL
}

echo "== database roles"
ensure_role svc_portal "$(secret pg-svc_portal)"
TELE_PASSWORD="$(aws secretsmanager get-secret-value --secret-id "$TELE_SECRET" --query SecretString --output text | jq -r .password)"
ensure_role svc_tele "$TELE_PASSWORD"
psql_su <<'SQL'
GRANT USAGE ON SCHEMA public TO svc_portal, svc_tele;
GRANT SELECT ON patients, lab_results TO svc_portal;
GRANT SELECT ON patients, medication_orders TO svc_tele;
SQL
echo "  svc_portal, svc_tele ready"

# svc_portal's credential, for Friday: recorded only when it changed, through
# a root-only file, never on a command line.
PARAM=/$PROJECT/monday/portal-db
WANT="$(jq -cn --arg a "$PRIVATE_IP" --arg p "$(secret pg-svc_portal)" '{address: $a, username: "svc_portal", password: $p}')"
if [[ "$(aws ssm get-parameter --name "$PARAM" --with-decryption --query Parameter.Value --output text)" != "$WANT" ]]; then
  REQ="$(umask 077; mktemp -p "$SECRETS")"
  jq -n --arg n "$PARAM" --arg v "$WANT" '{Name: $n, Value: $v, Type: "SecureString", Overwrite: true}' > "$REQ"
  aws ssm put-parameter --cli-input-json "file://$REQ" >/dev/null || { rm -f "$REQ"; exit 1; }
  rm -f "$REQ"
  echo "  recorded $PARAM"
fi
unset WANT

echo "== image into k3s"
docker build -q -t medcare-workload:dev "$REPO/apps/workloads" >/dev/null
docker save medcare-workload:dev | k3s ctr images import - >/dev/null
echo "  medcare-workload:dev imported"

echo "== Monday's secrets in Kubernetes"
kubectl apply -f "$REPO/infra/k8s/cloud/workloads.yaml" >/dev/null   # namespaces first
key() { aws ssm get-parameter --name "/$PROJECT/monday/aws-key/$1" --with-decryption --query Parameter.Value --output text; }
aws_secret() {  # aws_secret <namespace> <name> <key>
  local k; k="$(key "$3")"
  kubectl -n "$1" create secret generic "$2" \
    --from-literal=aws_access_key_id="$(jq -r .aws_access_key_id <<<"$k")" \
    --from-literal=aws_secret_access_key="$(jq -r .aws_secret_access_key <<<"$k")" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
}
if [[ "$TELE_SOURCE" == static ]]; then aws_secret telehealth telehealth-aws telehealth; fi
if [[ "$PORTAL_SOURCE" == static ]]; then
aws_secret portal portal-aws portal
kubectl -n portal create secret generic portal-db --from-literal=config.ini="$(cat <<EOF
# Patient portal -> EHR. Set up by the portal team.
[database]
host = $PRIVATE_IP
port = 5432
dbname = ehr
user = svc_portal
password = $(secret pg-svc_portal)
EOF
)" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi
for ns in portal telehealth; do
  kubectl -n "$ns" create configmap demo \
    --from-literal=portal-bucket="$PROJECT-portal-$ACCOUNT" \
    --from-literal=telehealth-secret="$([[ "$TELE_SOURCE" == idira ]] && echo "$TELE_PAM_SECRET" || echo "$TELE_SECRET")" \
    --from-literal=telehealth-secret-pair="$([[ "$TELE_SOURCE" == idira ]] && echo "$TELE_PAM_PAIR")" \
    --from-literal=secretsmanager-url="$([[ "$PORTAL_SOURCE" == idira || "$TELE_SOURCE" == idira ]] && echo "${IDIRA_SECRETS_MANAGER_URL:-}")" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
done
echo "  demo$([[ "$TELE_SOURCE" == static ]] && echo ", telehealth-aws")$([[ "$PORTAL_SOURCE" == static ]] && echo ", portal-db, portal-aws")"

echo "== workloads (portal: $PORTAL_SOURCE, telehealth reads: $([[ "$TELE_SOURCE" == idira ]] && echo "$TELE_PAM_SECRET" || echo "$TELE_SECRET"))"
kubectl apply -f "$REPO/infra/k8s/cloud/workloads.yaml" >/dev/null
if [[ "$PORTAL_SOURCE" == idira || "$TELE_SOURCE" == idira ]]; then
  # The SWA agent's standalone binary, for the pod to ask for its JWT-SVID.
  if [[ ! -x /opt/medcare-week/swa/bin/swa-agent ]]; then
    install -d -m 0755 /opt/medcare-week/swa/bin
    aws s3 cp --only-show-errors "s3://$PROJECT-$ACCOUNT/artifacts/swa/v1.2.2/binaries/swa-agent-linux-amd64" /opt/medcare-week/swa/bin/swa-agent
    chmod 0755 /opt/medcare-week/swa/bin/swa-agent
  fi
fi
if [[ "$PORTAL_SOURCE" == idira ]]; then
  kubectl apply -f "$REPO/infra/k8s/cloud/portal-friday.yaml" >/dev/null
  # Friday leaves nothing secret in the namespace.
  kubectl -n portal delete secret portal-db portal-aws --ignore-not-found >/dev/null
  echo "  portal on Idira; Secrets portal-db, portal-aws deleted"
fi
if [[ "$TELE_SOURCE" == idira ]]; then
  kubectl apply -f "$REPO/infra/k8s/cloud/telehealth-friday.yaml" >/dev/null
  kubectl -n telehealth delete secret telehealth-aws --ignore-not-found >/dev/null
  echo "  telehealth on Idira, serving mTLS; Secret telehealth-aws deleted"
elif [[ "$PORTAL_SOURCE" == idira ]]; then
  kubectl apply -f "$REPO/infra/k8s/cloud/telehealth-mtls.yaml" >/dev/null
  echo "  telehealth on its Monday key, serving mTLS to the portal"
fi
kubectl -n portal rollout restart deploy/patient-portal >/dev/null
kubectl -n telehealth rollout restart deploy/telehealth >/dev/null
kubectl -n portal rollout status deploy/patient-portal --timeout=3m
kubectl -n telehealth rollout status deploy/telehealth --timeout=3m

sleep 25
echo "== status after 25 s"
for svc in portal/patient-portal telehealth/telehealth; do
  ip="$(kubectl -n "${svc%/*}" get svc "${svc#*/}" -o jsonpath='{.spec.clusterIP}')"
  curl -s "http://$ip:9100/status" | jq -c '{workload, credential_source, ok, failed, last_error, db_user, last_document} + with_entries(select(.key | startswith("mtls_")))'
done

echo "== the metadata block"
# k3s's network-policy engine accepts the "except 169.254.169.254" egress
# policy but does not enforce it (measured 2026-11-03: a pod still got a
# metadata token). So the block is a host firewall rule: k3s pods
# (10.42.0.0/16) may not reach the metadata service. Docker's containers keep
# it (Friday's authn-iam uses the host role); the SWA agent is on the host
# network and is unaffected. A boot unit re-applies it after every start.
cat > /usr/local/sbin/medcare-imds-block <<'RULE'
#!/bin/sh
iptables -C FORWARD -s 10.42.0.0/16 -d 169.254.169.254/32 -j DROP 2>/dev/null \
  || iptables -I FORWARD 1 -s 10.42.0.0/16 -d 169.254.169.254/32 -j DROP
RULE
chmod 0755 /usr/local/sbin/medcare-imds-block
cat > /etc/systemd/system/medcare-imds-block.service <<'UNIT'
[Unit]
Description=MedCare week: k3s pods may not reach the EC2 metadata service
After=k3s.service
Wants=k3s.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/medcare-imds-block

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now medcare-imds-block.service >/dev/null 2>&1
/usr/local/sbin/medcare-imds-block
OUT="$(kubectl -n portal run imds-check --rm -i --restart=Never --image=curlimages/curl:8.11.1 -q -- \
  curl -s -m 3 -o /dev/null -w '%{http_code}' -X PUT http://169.254.169.254/latest/api/token \
  -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' 2>/dev/null || true)"
echo "  a pod asking the instance for its role: '${OUT:-000}' (want 000: no connection)"
[[ "${OUT:-000}" == "000" ]] || { echo "FAIL: pods can reach the instance metadata service" >&2; exit 1; }
