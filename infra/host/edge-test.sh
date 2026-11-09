#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the host: scripts/host-run.sh edge-test.sh <cloudfront-api-url>
#  Checks the public path end to end, going out to CloudFront and back:
#    without the FHIR client secret -> 401 from the gateway
#    with it                        -> 200, FHIR answers
#  The client secret never leaves the host.
# ---------------------------------------------------------------------------
set -uo pipefail
API="$1"
echo "== certificates"
docker logs caddy 2>&1 | grep -E "certificate obtained successfully|obtained certificate|tls.obtain" \
  | grep -oE '"identifier":"[^"]+"' | sort -u || echo "  (none logged yet)"
echo "== through CloudFront: $API"
code() { curl -s -o /tmp/edge-body -w '%{http_code}' -m 20 "$@"; }
echo "  /fhir/metadata without the client secret: HTTP $(code "$API/fhir/metadata")"
echo "  /fhir/metadata with it:                     HTTP $(code -H "Authorization: Bearer $(cat /opt/medcare-week/secrets/fhir-client-secret)" "$API/fhir/metadata") ($(jq -r '"FHIR \(.fhirVersion)"' /tmp/edge-body 2>/dev/null))"
echo "  a path that is not routed (/other):         HTTP $(code "$API/other")"
