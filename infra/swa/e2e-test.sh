#!/usr/bin/env bash
# Spike S1 end-to-end test. Runs ON the Linux host (through SSM): a pod in
# namespace spike, service account probe, with no credential, asks the SWA
# agent for a JWT-SVID, exchanges it with Secrets Manager (authn-jwt/
# swa-medcare-health) and reads data/medcare-week/spike/probe-secret.
# Needs /opt/medcare-week/swa/bin/swa-agent (the agent image is distroless,
# with no shell, so the test pod uses the standalone binary in a curl image).
# Usage: e2e-test.sh <bucket> <tenant subdomain>
BUCKET="${1:?bucket}"; TENANT="${2:?tenant subdomain}"
mkdir -p /opt/medcare-week/swa/bin
aws s3 cp --only-show-errors s3://$BUCKET/artifacts/swa/v1.2.2/binaries/swa-agent-linux-amd64 /opt/medcare-week/swa/bin/swa-agent
chmod 0755 /opt/medcare-week/swa/bin/swa-agent
kubectl -n spike delete pod s1-e2e --ignore-not-found >/dev/null
sed "s/__TENANT__/$TENANT/" <<'YAML' | kubectl apply -f - >/dev/null
apiVersion: v1
kind: Pod
metadata: {name: s1-e2e, namespace: spike, labels: {app: s1-e2e}}
spec:
  serviceAccountName: probe
  restartPolicy: Never
  volumes:
  - {name: agent-socket, hostPath: {path: /tmp/swa-agent, type: Directory}}
  - {name: swa-bin, hostPath: {path: /opt/medcare-week/swa/bin, type: Directory}}
  containers:
  - name: use-svid
    image: curlimages/curl:8.11.1
    command: ["/bin/sh","-c"]
    args:
    - |
      API=https://__TENANT__.secretsmgr.cyberark.cloud/api
      /opt/swa/swa-agent api fetch jwt --audience=conjur --socketPath=/tmp/swa-agent/public/api.sock --output=json > /tmp/out.json 2>&1
      SVID=$(grep -o 'eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*' /tmp/out.json | head -1)
      [ -n "$SVID" ] || { echo "no SVID"; cat /tmp/out.json; exit 1; }
      echo "1. JWT-SVID from the SWA agent: ${#SVID} bytes"
      CODE=$(curl -s -o /tmp/tok -w '%{http_code}' -X POST "$API/authn-jwt/swa-medcare-health/conjur/authenticate" -H 'Content-Type: application/x-www-form-urlencoded' -H 'Accept-Encoding: base64' --data-urlencode "jwt=$SVID")
      echo "2. exchange with Secrets Manager: HTTP $CODE"
      [ "$CODE" = 200 ] || { cat /tmp/tok; exit 1; }
      CODE=$(curl -s -o /tmp/val -w '%{http_code}' "$API/secrets/conjur/variable/data%2Fmedcare-week%2Fspike%2Fprobe-secret" -H "Authorization: Token token=\"$(cat /tmp/tok)\"")
      echo "3. read data/medcare-week/spike/probe-secret: HTTP $CODE -> $(cat /tmp/val)"
    volumeMounts: [{name: agent-socket, mountPath: /tmp/swa-agent}, {name: swa-bin, mountPath: /opt/swa}]
YAML
for i in $(seq 1 30); do p=$(kubectl -n spike get pod s1-e2e -o jsonpath='{.status.phase}'); case $p in Succeeded|Failed) break;; esac; sleep 3; done
echo "pod: $p"; kubectl -n spike logs s1-e2e 2>&1 | tail -8
