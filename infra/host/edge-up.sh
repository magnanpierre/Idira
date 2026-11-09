#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh edge-up.sh <vault-name> <api-name>
#  <acme-email> <secretshub-cidrs, comma-separated>). Brings up Caddy, the host's public TLS
#  entry point. Idempotent.
#
#  A site is enabled only once its DNS name resolves to this host's public
#  address: asking Let's Encrypt for a name that does not resolve yet fails,
#  and failures count against its rate limits.
#
#    <vault-name>  -> HashiCorp Vault, only from Secrets Hub's addresses
#    <api-name>    -> only with CloudFront's secret origin header:
#                     /fhir/* to the FHIR gateway; POST /clearinghouse/claims
#                     to the clearinghouse (a partner's API is reachable from
#                     anywhere: Tuesday's attacker uses it); everything else
#                     404, the clearinghouse's call log included.
#                     /console-api/* to the status page's backend, and /chat-api/*
#                     to the agent page's (each checks every call's Identity token).
#                     /mcp only while $EDGE/mcp-open exists (make mcp-open, make
#                     mcp-close), for the Identity Broker. The broker calls it
#                     anonymously, so it answers anyone who learns the URL. Synthetic
#                     data only, and closed unless a session needs it.
# ---------------------------------------------------------------------------
set -euo pipefail
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
REPO=/opt/medcare-week/repo
VAULT_NAME="$1" API_NAME="$2" ACME_EMAIL="$3"
SECRETSHUB_CIDRS="${4//,/ }"
EDGE=/opt/medcare-week/edge
install -d -m 0755 "$EDGE"

TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
imds() { curl -s -H "X-aws-ec2-metadata-token: $TOKEN" "http://169.254.169.254/latest/$1"; }
export AWS_REGION="$(imds dynamic/instance-identity/document | jq -r .region)"
PUBLIC_IP="$(imds meta-data/public-ipv4)"
PRIVATE_IP="$(imds meta-data/local-ipv4)"
# The status page's backend listens on the datacentre network's gateway address: reachable
# from Caddy's container, not from outside the host (the security group
# admits only CloudFront, on 443).
CONSOLE_ADDR="$(docker network inspect datacentre -f '{{(index .IPAM.Config 0).Gateway}}'):8088"
CHAT_ADDR="$(docker network inspect datacentre -f '{{(index .IPAM.Config 0).Gateway}}'):8089"
if [[ -e "$EDGE/mcp-open" ]]; then
  MCP_ROUTE="handle /mcp {
			reverse_proxy $PRIVATE_IP:30081
		}"
else
  MCP_ROUTE=""
fi
ORIGIN_TOKEN="$(aws ssm get-parameter --name /medcare-week/edge/origin-token --with-decryption --query Parameter.Value --output text)"

points_here() { getent ahostsv4 "$1" | awk '{print $1}' | grep -qx "$PUBLIC_IP"; }

kubectl apply -f "$REPO/infra/k8s/clinical/gateway-nodeport.yaml" >/dev/null

{
  printf '{\n\temail %s\n}\n\n' "$ACME_EMAIL"
  if points_here "$VAULT_NAME"; then
    cat <<EOF
$VAULT_NAME {
	# HTTP-01 on port 80: 443 is closed to Let's Encrypt, so TLS-ALPN-01 would
	# fail -- silently, at renewal time.
	tls {
		issuer acme {
			disable_tlsalpn_challenge
		}
	}
	@secretshub remote_ip $SECRETSHUB_CIDRS
	handle @secretshub {
		reverse_proxy vault:8200
	}
	handle {
		respond "forbidden" 403
	}
}

EOF
    echo "site: $VAULT_NAME enabled" >&2
  else
    echo "site: $VAULT_NAME skipped -- its DNS does not point at $PUBLIC_IP yet" >&2
  fi
  if points_here "$API_NAME"; then
    cat <<EOF
$API_NAME {
	tls {
		issuer acme {
			disable_tlsalpn_challenge
		}
	}
	@cloudfront header X-Origin-Token "$ORIGIN_TOKEN"
	handle @cloudfront {
		@claims {
			method POST
			path /clearinghouse/claims
		}
		handle @claims {
			uri strip_prefix /clearinghouse
			# CloudFront put the caller's address in X-Forwarded-For; only
			# CloudFront gets here (the origin token), so pass it on.
			reverse_proxy clearinghouse:8080 {
				header_up X-Forwarded-For {http.request.header.X-Forwarded-For}
			}
		}
		# The status page's API (apps/status on this host): its page is on
		# S3 behind the control site. Signed-in viewers only: the backend
		# checks every call's Identity token.
		handle_path /console-api/* {
			reverse_proxy $CONSOLE_ADDR
		}
		handle_path /chat-api/* {
			reverse_proxy $CHAT_ADDR
		}
		handle /fhir/* {
			reverse_proxy $PRIVATE_IP:30080
		}
		$MCP_ROUTE
		handle {
			respond "not found" 404
		}
	}
	handle {
		respond "forbidden" 403
	}
}
EOF
    echo "site: $API_NAME enabled" >&2
  else
    echo "site: $API_NAME skipped -- its DNS does not point at $PUBLIC_IP yet" >&2
  fi
} > "$EDGE/Caddyfile.new"
(umask 077; mv "$EDGE/Caddyfile.new" "$EDGE/Caddyfile"); chmod 0644 "$EDGE/Caddyfile"

docker compose -f "$REPO/datacentre/edge.yml" up -d --force-recreate 2>&1 | tail -2
docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 || true
sleep 15
echo "== caddy"
docker logs caddy --since 2m 2>&1 | grep -iE "certificate obtained|error|failed|listening" | tail -6 | cut -c1-220 || true
echo "  running: $(docker inspect -f "{{.State.Status}}" caddy)"
