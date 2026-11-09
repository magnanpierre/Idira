#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh chat-up.sh ...).
#    chat-up.sh <issuer> <client-id> <site-origin> <api-origin> <broker-url> <scheduler> <physician>
#
#  Installs and (re)starts the agent demo's backend, as the ordinary user
#  medcare-chat, on the datacentre network's gateway, port 8089, which only Caddy's
#  container can reach. Caddy routes /chat-api/* here.
#
#  It holds a copy of the MCP server's API key, because the key flow is exactly an
#  agent config holding a key. infra/host/agents-up.sh writes it.
#
#  It ends by checking the ordinary user really cannot read what it must not.
# ---------------------------------------------------------------------------
set -euo pipefail
REPO=/opt/medcare-week/repo
VENV=/opt/medcare-week/chat-venv
DIR=/opt/medcare-week/chat
USER_NAME=medcare-chat
ISSUER="${1:?usage: chat-up.sh <issuer> <client-id> <site-origin> <api-origin> <broker-url> <scheduler> <physician>}"
CLIENT_ID="${2:?}" SITE_ORIGIN="${3:?}" API_ORIGIN="${4:?}" BROKER_URL="${5:?}" SCHEDULER="${6:?}" PHYSICIAN="${7:?}"
[[ "$ISSUER" =~ ^https://[a-z0-9.-]+/[A-Za-z0-9_-]+/$ && "$CLIENT_ID" =~ ^[a-f0-9-]+$ && "$SITE_ORIGIN" =~ ^https://[a-z0-9.-]+$ \
   && "$API_ORIGIN" =~ ^https://[a-z0-9.-]+$ && "$BROKER_URL" =~ ^https://[a-z0-9./-]+$ \
   && "$SCHEDULER" =~ ^[a-z0-9._@-]+$ && "$PHYSICIAN" =~ ^[a-z0-9._@-]+$ ]] || { echo "bad settings" >&2; exit 2; }
BIND="$(docker network inspect datacentre -f '{{(index .IPAM.Config 0).Gateway}}')"

echo "== the user and its files"
id -u "$USER_NAME" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$USER_NAME"
usermod -aG medcare-status "$USER_NAME"   # to read services.json, nothing more
install -d -m 0750 -o root -g "$USER_NAME" "$DIR"
[[ -s "$DIR/mcp-api-key" ]] || { echo "no MCP key yet: run make agents first" >&2; exit 1; }

if [[ ! -x "$VENV/bin/uvicorn" ]]; then
  python3 -m venv "$VENV"
fi
"$VENV/bin/pip" install -q --disable-pip-version-check fastapi==0.115.6 "uvicorn==0.34.0" boto3==1.43.114 "pyjwt[crypto]==2.10.1"

REGION="$(curl -s -H "X-aws-ec2-metadata-token: $(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')" http://169.254.169.254/latest/meta-data/placement/region)"

cat > /etc/systemd/system/medcare-chat.service <<UNIT
[Unit]
Description=MedCare demo: the agent page's API (behind Caddy only)
After=network-online.target docker.service k3s.service

[Service]
User=$USER_NAME
Group=$USER_NAME
SupplementaryGroups=medcare-status
WorkingDirectory=$REPO/apps/chat
Environment=AWS_REGION=$REGION
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=IDENTITY_ISSUER=$ISSUER
Environment=IDENTITY_CLIENT_ID=$CLIENT_ID
Environment=SITE_ORIGIN=$SITE_ORIGIN
Environment=SELF_URL=$API_ORIGIN/chat-api
Environment=BROKER_URL=$BROKER_URL
Environment=DEMO_SCHEDULER=$SCHEDULER
Environment=DEMO_PHYSICIAN=$PHYSICIAN
ExecStart=$VENV/bin/uvicorn api:app --host $BIND --port 8089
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
systemctl enable medcare-chat.service >/dev/null 2>&1
systemctl restart medcare-chat.service
for i in $(seq 1 20); do [[ "$(curl -s -o /dev/null -w '%{http_code}' "http://$BIND:8089/api/config")" == 200 ]] && break; sleep 1; done

echo "== checks"
echo "  backend: $(systemctl is-active medcare-chat) as $(systemctl show -p User --value medcare-chat) on $BIND:8089"
echo "  an API call from nobody: HTTP $(curl -s -o /dev/null -w '%{http_code}' "http://$BIND:8089/api/config") (want 200; the key flow needs no sign-in)"
echo "  an API call with a bad session: HTTP $(curl -s -o /dev/null -w '%{http_code}' -H 'X-Agent-Session: none' "http://$BIND:8089/api/config") (want 401)"
FAILED=0
refuse() {
  local what="$1"; shift
  if runuser -u "$USER_NAME" -- test "$@" 2>/dev/null; then echo "  FAIL: $USER_NAME can $what"; FAILED=1
  else echo "  ok: $USER_NAME cannot $what"; fi
}
refuse "read the host's secrets" -r /opt/medcare-week/secrets/postgres-superuser
refuse "read the k3s kubeconfig" -r /etc/rancher/k3s/k3s.yaml
refuse "use the Docker socket" -w /var/run/docker.sock
exit "$FAILED"
