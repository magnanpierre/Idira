#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Creates the demo's S3 bucket (Terraform state, artifacts): versioned,
#  encrypted and private. Run by `make bucket`, and by `make bootstrap`,
#  which then applies the control stack.
#
#  Safe to re-run: every step checks before it creates. Settings come from
#  config.env. It refuses to run against any account but EXPECTED_ACCOUNT.
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
set -a; source "$ROOT/config.env"; set +a
: "${AWS_PROFILE:?}" "${AWS_REGION:?}" "${EXPECTED_ACCOUNT:?}" "${PROJECT:?}" "${IDENTITY_ISSUER:?}"
export AWS_PROFILE AWS_REGION AWS_PAGER=""

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
if [[ "$ACCOUNT" != "$EXPECTED_ACCOUNT" ]]; then
  echo "profile $AWS_PROFILE is account $ACCOUNT, but config.env expects $EXPECTED_ACCOUNT. Stopping." >&2
  exit 1
fi
BUCKET="${PROJECT}-${ACCOUNT}"
say "Account $ACCOUNT, region $AWS_REGION, bucket $BUCKET"

command -v terraform >/dev/null || { echo "terraform is not installed" >&2; exit 1; }
TF="$(terraform version -json | jq -r .terraform_version)"
[[ "$(printf '%s\n1.10.0\n' "$TF" | sort -V | head -1)" == "1.10.0" ]] \
  || { echo "terraform $TF is too old; S3 state locking needs 1.10 or later" >&2; exit 1; }

if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "bucket exists"
else
  if [[ "$AWS_REGION" == "us-east-1" ]]; then
    aws s3api create-bucket --bucket "$BUCKET" >/dev/null
  else
    aws s3api create-bucket --bucket "$BUCKET" \
      --create-bucket-configuration LocationConstraint="$AWS_REGION" >/dev/null
  fi
  echo "bucket created"
fi
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket "$BUCKET" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-bucket-tagging --bucket "$BUCKET" \
  --tagging "TagSet=[{Key=Project,Value=$PROJECT},{Key=Stack,Value=bootstrap}]"
# Old state versions are kept 30 days, then removed, so versioning costs pennies.
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration \
  '{"Rules":[{"ID":"expire-old-versions","Status":"Enabled","Filter":{},"NoncurrentVersionExpiration":{"NoncurrentDays":30}}]}'
echo "bucket is private, versioned and encrypted"
