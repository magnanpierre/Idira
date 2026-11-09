#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh scenario2.sh <step>).
#  Scenario 2, Tuesday: the key got out.
#
#    leak             Gitea up; the claims script, key inside, in a public repo
#    attack [n]       the attacker (Lambda, us-west-2) runs the leaked script
#                     against the clearinghouse's public address: n claims
#    log [n]          the clearinghouse's last n calls: who used which key
#    rotate monday    the partner issues a new key; MedCare updates Vault and
#                     misses the copy in the claims script
#    rotate friday    the partner issues a new key; the operator then sets it
#                     once in Secrets Manager (make s2-rotate-friday does both)
#    reset            back to Tuesday morning: the script holds the CURRENT key
#                     again, and the repository leaks it
#
#  A new key is the clearinghouse's decision: the host generates it, the
#  clearinghouse accepts only it from that moment, and the host records it in
#  Parameter Store for Secrets Manager. No key is ever printed: only its
#  fingerprint, the first 8 hex digits of its SHA-256, as the clearinghouse
#  logs it.
# ---------------------------------------------------------------------------
set -euo pipefail
REPO=/opt/medcare-week/repo
SECRETS=/opt/medcare-week/secrets
M=/opt/medcare-week/monday
CH=/opt/medcare-week/clearinghouse
PARAM=/medcare-week/monday/clearinghouse-api-key
GITEA=http://127.0.0.1:3000
OWNER=medcare-billing REPO_NAME=claims-scripts

TOKEN="$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
export AWS_REGION="$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/region)"

secret() { cat "$SECRETS/$1"; }
fp() { printf '%s' "$1" | sha256sum | cut -c1-8; }
tmpfile() { (umask 077; mktemp -p "$SECRETS"); }

monday_script() {
  printf '# submit-claims: nightly claims upload\nCLEARINGHOUSE_API_KEY=%s\n' "$(secret clearinghouse-api-key)"
}

record_key() {  # the host's key -> Parameter Store, via a root-only file
  local req; req="$(tmpfile)"
  jq -n --arg n "$PARAM" --arg v "$(secret clearinghouse-api-key)" \
    '{Name: $n, Value: $v, Type: "SecureString", Overwrite: true}' > "$req"
  aws ssm put-parameter --cli-input-json "file://$req" >/dev/null || { rm -f "$req"; exit 1; }
  rm -f "$req"
}

gitea_up() {
  docker compose -f "$REPO/datacentre/gitea.yml" up -d 2>&1 | grep -vE '^\s*$' | tail -1
  for i in $(seq 1 60); do curl -sf "$GITEA/api/healthz" >/dev/null && break; sleep 2; done
  # The owner signs in with a token kept with the host's other secrets; its
  # password is random and never kept. (A new volume means a new owner.)
  if ! docker exec gitea gitea admin user list 2>/dev/null | awk '{print $2}' | grep -qx "$OWNER"; then
    docker exec gitea gitea admin user create --username "$OWNER" --email billing@medcare.example \
      --random-password --must-change-password=false --admin >/dev/null
    rm -f "$SECRETS/gitea-token"
  fi
  if [[ ! -s "$SECRETS/gitea-token" ]]; then
    (umask 077; docker exec gitea gitea admin user generate-access-token --username "$OWNER" \
      --token-name "scenario2-$(date +%s)" --scopes write:repository,write:user --raw > "$SECRETS/gitea-token")
  fi
}

gapi() {  # gapi <method> <path> [json | @file]: Gitea API as the repository owner
  curl -s -X "$1" -H "Authorization: token $(secret gitea-token)" -H 'Content-Type: application/json' \
    "$GITEA/api/v1$2" ${3:+--data "$3"}
}

leak() {
  gitea_up
  # A fresh repository each time: its history is the leak, nothing else.
  gapi DELETE "/repos/$OWNER/$REPO_NAME" >/dev/null
  gapi POST /user/repos "$(jq -nc --arg n "$REPO_NAME" '{name: $n, private: false,
    description: "Billing automation (copied from the claims server)"}')" >/dev/null
  # Committed eleven days ago, as the researcher's email says.
  local when; when="$(date -u -d '11 days ago' +%Y-%m-%dT%H:%M:%SZ)"
  local req; req="$(tmpfile)"
  jq -n --arg c "$(base64 -w0 "$M/claims/submit-claims.env")" --arg d "$when" \
    '{content: $c, message: "add claims upload config", dates: {author: $d, committer: $d},
      author: {name: "P. Natarajan", email: "p.natarajan@medcare.example"}}' > "$req"
  gapi POST "/repos/$OWNER/$REPO_NAME/contents/submit-claims.env" "@$req" >/dev/null
  rm -f "$req"
  local leaked; leaked="$(curl -s "$GITEA/$OWNER/$REPO_NAME/raw/branch/main/submit-claims.env" | sed -n 's/^CLEARINGHOUSE_API_KEY=//p')"
  echo "leaked: $GITEA/$OWNER/$REPO_NAME (public, committed $when)"
  echo "  key in the repository: $(fp "$leaked")   key the clearinghouse accepts: $(fp "$(cat "$CH/api-key")")"
}

attack() {
  # What an attacker does: read the public file, anonymously, and run it.
  local leaked; leaked="$(curl -sf "$GITEA/$OWNER/$REPO_NAME/raw/branch/main/submit-claims.env" | sed -n 's/^CLEARINGHOUSE_API_KEY=//p')"
  [[ -n "$leaked" ]] || { echo "nothing leaked yet: run leak first" >&2; exit 1; }
  local req out; req="$(tmpfile)"; out="$(tmpfile)"
  jq -n --arg k "$leaked" --argjson n "${1:-3}" '{key: $k, claims: $n}' > "$req"
  aws lambda invoke --region us-west-2 --function-name medcare-week-attacker \
    --cli-binary-format raw-in-base64-out --payload "fileb://$req" "$out" >/dev/null || { rm -f "$req" "$out"; exit 1; }
  rm -f "$req"
  echo "attacker (Lambda, $(jq -r .from_region "$out")), key $(jq -r .key "$out"): $(jq -r .accepted "$out") of $(jq '.attempts | length' "$out") claims accepted"
  jq -r '.attempts[] | "  \(.claim)  HTTP \(.status)\(if .error then "  " + .error else "" end)"' "$out"
  rm -f "$out"
}

log() {
  curl -s http://127.0.0.1:9180/calls | jq -r --argjson n "${1:-12}" '
    "clearinghouse accepts key \(.valid_key)",
    (.calls[:$n][] | "  \(.t | strftime("%H:%M:%SZ"))  key \(.key)  \(if .accepted then "ACCEPTED" else "REFUSED " end)  from \(.from)  \(.agent)")'
}

rotate() {
  [[ "${1:-}" == monday || "${1:-}" == friday ]] || { echo "rotate monday|friday" >&2; exit 2; }
  local old; old="$(fp "$(secret clearinghouse-api-key)")"
  (umask 077; openssl rand -hex 16 > "$SECRETS/clearinghouse-api-key.new"; mv "$SECRETS/clearinghouse-api-key.new" "$SECRETS/clearinghouse-api-key")
  # The partner: from now on only the new key is accepted.
  (umask 022; secret clearinghouse-api-key > "$CH/api-key.new"; mv "$CH/api-key.new" "$CH/api-key")
  record_key
  echo "clearinghouse: new key $(fp "$(secret clearinghouse-api-key)") issued; $old refused from now on"
  if [[ "$1" == monday ]]; then
    # MedCare updates the copy it knows about. The one pasted into the
    # claims script is forgotten, as it was in the story.
    bash "$REPO/infra/host/datacentre-up.sh" seed
    echo "monday: Vault updated; $M/claims/submit-claims.env still holds $old"
  else
    echo "friday: now set it once in Secrets Manager (make s2-rotate-friday does)"
  fi
}

reset() {
  # Tuesday morning: the script's copy matches the clearinghouse again, Vault
  # too, and the repository leaks that key. The key itself moves forward.
  (umask 022; secret clearinghouse-api-key > "$CH/api-key.new"; mv "$CH/api-key.new" "$CH/api-key")
  monday_script > "$M/claims/submit-claims.env.new"; chmod 0644 "$M/claims/submit-claims.env.new"
  mv "$M/claims/submit-claims.env.new" "$M/claims/submit-claims.env"
  bash "$REPO/infra/host/datacentre-up.sh" seed
  record_key
  leak
  # A clean log for the next run: its calls are held in memory. Earlier runs'
  # addresses would otherwise read as extra callers.
  docker restart clearinghouse >/dev/null 2>&1 || true
}

case "${1:-}" in
  leak) leak ;;
  attack) attack "${2:-3}" ;;
  log) log "${2:-12}" ;;
  rotate) rotate "${2:-}" ;;
  reset) reset ;;
  *) sed -n '3,20p' "$0"; exit 2 ;;
esac
