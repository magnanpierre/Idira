#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (make questions). Puts the evidence the operator's machine
#  collected where the status page reads it. Metadata only: tenant/questions.py.
# ---------------------------------------------------------------------------
set -euo pipefail
DIR=/opt/medcare-week/status
tmp="$(mktemp "$DIR/evidence.XXXXXX")"
aws s3 cp --only-show-errors "s3://${1:?bucket}/artifacts/status/evidence.json" "$tmp"
jq -e '.at and .discover and .control and .govern' "$tmp" >/dev/null
# Vault's owners, from its metadata: Vault answers only Secrets Hub from outside. No value is read.
T="$(cat /opt/medcare-week/secrets/vault-root-token)"
for name in $(jq -r '.discover.stores[] | select(.kind == "HashiCorp Vault") | .secrets_list[].name' "$tmp"); do
  owner="$(docker exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN="$T" vault vault kv metadata get -format=json "medcare/$name" | jq -r '.data.custom_metadata.owner // empty')"
  jq --arg n "$name" --arg o "$owner" '(.discover.stores[] | select(.kind == "HashiCorp Vault") | .secrets_list[] | select(.name == $n) | .owner) = (if $o == "" then null else $o end)' "$tmp" > "$tmp.new" && mv "$tmp.new" "$tmp"
done
chgrp "$(stat -c %G "$DIR/services.json")" "$tmp"; chmod 0640 "$tmp"; mv "$tmp" "$DIR/evidence.json"
jq -c '{secrets: .discover.total, reads: .control.reads, audit: .govern.audit_records, failures: .govern.failures}' "$DIR/evidence.json"
