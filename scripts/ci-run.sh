#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Run a workflow and show what it proved: the token's claims, the sign-in, the
#  AWS key's kind (first four characters) and the deploy.
#
#    scripts/ci-run.sh [repository]     default: this repository
#
#  Exits with the run's own result, so a refused run exits non-zero.
# ---------------------------------------------------------------------------
set -uo pipefail
REPO="${1:-$(gh repo view --json nameWithOwner -q .nameWithOwner)}"
BEFORE="$(gh run list -R "$REPO" -w portal-deploy -e workflow_dispatch -L1 --json databaseId -q '.[0].databaseId // 0')"
gh workflow run portal-deploy -R "$REPO" || exit 1
RUN=""
for _ in $(seq 1 30); do
  RUN="$(gh run list -R "$REPO" -w portal-deploy -e workflow_dispatch -L1 --json databaseId -q '.[0].databaseId // 0')"
  [[ "$RUN" != "$BEFORE" && "$RUN" != 0 ]] && break
  RUN=""; sleep 2
done
[[ -n "$RUN" ]] || { echo "the run did not start" >&2; exit 1; }
gh run watch "$RUN" -R "$REPO" --exit-status >/dev/null 2>&1; RESULT=$?
echo "run $RUN in $REPO: $(gh run view "$RUN" -R "$REPO" --json conclusion -q .conclusion)"
gh run view "$RUN" -R "$REPO" --log 2>/dev/null | cut -f3- | sed -E 's/^[0-9T:.Z-]+ //' \
  | grep -E '^\{"workflow"|"(workflow|repository|ref|exp)":|^authenticated as|^AWS key kind|^deployed run|^RESULT:|^##\[error\]' \
  | grep -vE 'echo|jq |\[ "' | sed 's/^/  /'
exit "$RESULT"
