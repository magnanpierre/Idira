#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh status-up.sh ...).
#    status-up.sh <issuer> <client-id> <site-origin>
#
#  Installs and (re)starts the status page's BACKEND, and removes the old
#  console: its systemd unit and its virtualenv.
#
#  medcare-status   the backend, as an ordinary user, on the datacentre
#                   network's gateway, port 8088, which only Caddy's container
#                   can reach. Caddy routes /console-api/* here.
#  medcare-fingerprints
#                   a root timer writing fingerprints.json every 10 s: hashes
#                   only, so the page never queries PostgreSQL.
#  services.json    written here, as root: the k3s services' addresses, because
#                   the page's user cannot run kubectl. If a service is ever
#                   recreated, run this again; until then the page shows that
#                   workload as unreachable.
#
#  It ends by checking the ordinary user really cannot read what it must not.
# ---------------------------------------------------------------------------
set -euo pipefail
REPO=/opt/medcare-week/repo
VENV=/opt/medcare-week/status-venv
DIR=/opt/medcare-week/status
USER_NAME=medcare-status
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
ISSUER="${1:?usage: status-up.sh <issuer> <client-id> <site-origin>}"
CLIENT_ID="${2:?client id}" SITE_ORIGIN="${3:?site origin}"
[[ "$ISSUER" =~ ^https://[a-z0-9.-]+/[A-Za-z0-9_-]+/$ && "$CLIENT_ID" =~ ^[a-f0-9-]+$ && "$SITE_ORIGIN" =~ ^https://[a-z0-9.-]+$ ]] \
  || { echo "bad sign-in settings" >&2; exit 2; }
BIND="$(docker network inspect datacentre -f '{{(index .IPAM.Config 0).Gateway}}')"

echo "== the old console"
if systemctl list-unit-files medcare-console.service --no-legend 2>/dev/null | grep -q medcare-console; then
  systemctl disable --now medcare-console.service >/dev/null 2>&1 || true
  rm -f /etc/systemd/system/medcare-console.service
  systemctl daemon-reload
  echo "  removed unit medcare-console"
else
  echo "  no unit medcare-console"
fi
rm -rf /opt/medcare-week/console-venv

echo "== the user and its files"
id -u "$USER_NAME" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$USER_NAME"
install -d -m 0750 -o root -g "$USER_NAME" "$DIR"

if [[ ! -x "$VENV/bin/uvicorn" ]]; then
  dpkg -s python3-venv >/dev/null 2>&1 || { apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv >/dev/null; }
  python3 -m venv "$VENV"
fi
"$VENV/bin/pip" install -q --disable-pip-version-check fastapi==0.115.6 "uvicorn==0.34.0" boto3==1.43.114 "pyjwt[crypto]==2.10.1"

TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
IDENTITY="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/dynamic/instance-identity/document)"
REGION="$(jq -r .region <<<"$IDENTITY")"
ACCOUNT="$(jq -r .accountId <<<"$IDENTITY")"

ip_of() { kubectl -n "$1" get svc "$2" -o jsonpath='{.spec.clusterIP}'; }
tmp="$(mktemp "$DIR/services.XXXXXX")"
jq -n --arg portal "$(ip_of portal patient-portal)" --arg tele "$(ip_of telehealth telehealth)" \
  --arg agent "$(ip_of agents prior-auth-agent)" --arg mcp "$(ip_of agents mcp-server)" \
  --arg arn "arn:aws:lambda:$REGION:$ACCOUNT:function:medcare-week-reminders" \
  --arg bucket "medcare-week-portal-$ACCOUNT" \
  '{addresses: {"patient-portal": $portal, telehealth: $tele, "prior-auth-agent": $agent, "mcp-server": $mcp},
    reminders_arn: $arn, portal_bucket: $bucket}' > "$tmp"
chgrp "$USER_NAME" "$tmp"; chmod 0640 "$tmp"; mv "$tmp" "$DIR/services.json"
jq -c .addresses "$DIR/services.json" | sed 's/^/  services: /'

echo "== the fingerprint timer"
cat > /etc/systemd/system/medcare-fingerprints.service <<UNIT
[Unit]
Description=MedCare demo: fingerprints of the EHR accounts' password hashes, for the status page
After=docker.service

[Service]
Type=oneshot
ExecStart=/bin/bash $REPO/infra/host/status-fingerprints.sh
UNIT
cat > /etc/systemd/system/medcare-fingerprints.timer <<UNIT
[Unit]
Description=MedCare demo: write the EHR fingerprints every 10 s

[Timer]
OnBootSec=30s
OnUnitInactiveSec=10s
AccuracySec=1s

[Install]
WantedBy=timers.target
UNIT

echo "== the backend"
cat > /etc/systemd/system/medcare-status.service <<UNIT
[Unit]
Description=MedCare demo status: the read-only page's API (behind Caddy only)
After=network-online.target docker.service k3s.service

[Service]
User=$USER_NAME
Group=$USER_NAME
WorkingDirectory=$REPO/apps/status
Environment=AWS_REGION=$REGION
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=IDENTITY_ISSUER=$ISSUER
Environment=IDENTITY_CLIENT_ID=$CLIENT_ID
Environment=SITE_ORIGIN=$SITE_ORIGIN
Environment=STATUS_DIR=$DIR
ExecStart=$VENV/bin/uvicorn api:app --host $BIND --port 8088
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
ProtectKernelTunables=true
ProtectControlGroups=true
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now medcare-fingerprints.timer >/dev/null 2>&1
systemctl start medcare-fingerprints.service
systemctl enable medcare-status.service >/dev/null 2>&1
systemctl restart medcare-status.service
for i in $(seq 1 20); do curl -sf "http://$BIND:8088/auth/config" >/dev/null && break; sleep 1; done

echo "== checks"
echo "  backend: $(systemctl is-active medcare-status) as $(systemctl show -p User --value medcare-status) on $BIND:8088"
echo "  timer: $(systemctl is-active medcare-fingerprints.timer), fingerprints: $(jq -c '.roles | length' "$DIR/fingerprints.json") accounts"
echo "  sign-in config: $(curl -s "http://$BIND:8088/auth/config" | jq -c '{client_id, redirect_uri}')"
echo "  an API call without a token: HTTP $(curl -s -o /dev/null -w '%{http_code}' "http://$BIND:8088/api/status") (want 401)"
FAILED=0
refuse() {  # refuse <description> <test args...>: the ordinary user must fail this test
  local what="$1"; shift
  if runuser -u "$USER_NAME" -- test "$@" 2>/dev/null; then echo "  FAIL: $USER_NAME can $what"; FAILED=1
  else echo "  ok: $USER_NAME cannot $what"; fi
}
refuse "read the host's secrets" -r /opt/medcare-week/secrets/postgres-superuser
refuse "read the k3s kubeconfig" -r /etc/rancher/k3s/k3s.yaml
refuse "use the Docker socket" -w /var/run/docker.sock
exit "$FAILED"
