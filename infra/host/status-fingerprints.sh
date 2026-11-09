#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host as root, every 10 s, from the timer status-up.sh
#  installs. Writes a fingerprint of each EHR account's stored password hash,
#  so the status page's C4 panel moves during a rotation without the page ever
#  querying PostgreSQL.
#
#  Hashes only: never a password, and the fingerprint is the first 12 characters
#  of the SHA-256 of the stored hash.
#
#  The superuser password reaches `docker exec` through its environment, not its
#  command line, because any local user can read a command line with `ps`, and
#  this runs every 10 s beside an ordinary user.
#
#  If PostgreSQL does not answer, the last file stays, and the page marks it
#  stale by its age.
# ---------------------------------------------------------------------------
set -euo pipefail
SECRETS=/opt/medcare-week/secrets
OUT=/opt/medcare-week/status/fingerprints.json
ROLES="'svc_hl7','ehr_hl7_a','ehr_hl7_b','ehr_pharm_a','ehr_pharm_b','ehr_tele_a','ehr_tele_b'"

rows="$(PGPASSWORD="$(cat "$SECRETS/postgres-superuser")" docker exec -e PGPASSWORD ehr-postgres \
  psql -h 127.0.0.1 -U postgres -d ehr -At -F ' ' -c \
  "SELECT rolname, left(encode(sha256(convert_to(coalesce(rolpassword,''),'UTF8')),'hex'),12) FROM pg_authid WHERE rolname IN ($ROLES) ORDER BY rolname")"
[[ -n "$rows" ]]

tmp="$(mktemp "$OUT.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
jq -Rn --argjson at "$(date +%s)" '{at: $at, roles: ([inputs | split(" ") | {(.[0]): .[1]}] | add)}' <<<"$rows" > "$tmp"
chgrp medcare-status "$tmp"
chmod 0640 "$tmp"
mv "$tmp" "$OUT"
trap - EXIT
