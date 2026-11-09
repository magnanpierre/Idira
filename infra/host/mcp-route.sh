#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Runs ON the Linux host (scripts/host-run.sh mcp-route.sh ...).
#    mcp-route.sh open|close <vault-name> <api-name> <acme-email> <secretshub-cidrs>
#
#  Opens or closes Caddy's /mcp route, by a marker file that edge-up.sh reads, so a
#  later `make edge` keeps the choice. Closed is the default.
# ---------------------------------------------------------------------------
set -euo pipefail
MARKER=/opt/medcare-week/edge/mcp-open
case "${1:-}" in
  open) touch "$MARKER" ;;
  close) rm -f "$MARKER" ;;
  *) echo "open or close" >&2; exit 2 ;;
esac
shift
bash /opt/medcare-week/repo/infra/host/edge-up.sh "$@"
echo "/mcp: $([[ -e "$MARKER" ]] && echo open || echo closed)"
