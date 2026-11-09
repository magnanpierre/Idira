#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  The other-repository refusal. Puts test/refusal/portal-deploy.yml in a separate
#  private repository (created if absent) and runs it. The tenant must refuse it:
#  its `repository` claim is not GITHUB_REPOSITORY in config.env. Exits 0 only if it is refused.
# ---------------------------------------------------------------------------
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
set -a; source "$ROOT/config.env"; set +a
OWNER="$(gh api user -q .login)"
REPO="$OWNER/idiranhi-refusal-test"
PATH_IN_REPO=.github/workflows/portal-deploy.yml

gh repo view "$REPO" >/dev/null 2>&1 || { gh repo create "$REPO" --private --add-readme \
  --description "Test only: proves a copy of portal-deploy is refused." >/dev/null || exit 1; sleep 3; }
gh variable set TENANT_SUBDOMAIN --repo "$REPO" --body "$TENANT_SUBDOMAIN" || exit 1
SHA="$(gh api "repos/$REPO/contents/$PATH_IN_REPO" -q .sha 2>/dev/null || true)"
base64 < "$ROOT/test/refusal/portal-deploy.yml" | tr -d '\n' \
  | jq -Rs --arg sha "$SHA" '{message: "the refusal test", content: .} + (if $sha != "" then {sha: $sha} else {} end)' \
  | gh api -X PUT "repos/$REPO/contents/$PATH_IN_REPO" --input - >/dev/null || exit 1
sleep 5
OUT="$("$ROOT/scripts/ci-run.sh" "$REPO")"; CODE=$?
echo "$OUT"
if [[ "$CODE" == 0 ]]; then echo "NOT REFUSED: the tenant let another repository in"; exit 1; fi
echo "$OUT" | grep -q 'RESULT: Secrets Manager answered HTTP 401' || { echo "the run failed, but not with a 401: this proves nothing"; exit 1; }
echo "REFUSED by the tenant: same workflow name, valid GitHub token, wrong repository"
