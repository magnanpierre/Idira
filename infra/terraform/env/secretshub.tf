# ---------------------------------------------------------------------------
#  Secrets Hub may write ONE thing into AWS Secrets Manager: the telehealth
#  accounts, synced from the MedCare-EHR-Telehealth safe.
#
#  The trust role is NOT this repo's. Secrets Hub issues one role name per
#  tenant and this account's was created by an earlier demo's onboarding;
#  it carries CyberArk's own inline "SecretsHubDiscovery" (list and describe
#  only). Terraform therefore never creates, imports or edits the role: it
#  adds this one inline policy beside it, and Pack removes exactly that.
#
#  Scope: Secrets Hub names each target secret after its SOURCE SAFE (the
#  sync policy has no name field), and IAM resource matching is
#  case-sensitive, so the prefix is exactly the safe's name. Only the
#  Telehealth safe is synced to AWS (one safe per workload): ehr_admin, in
#  MedCare-EHR-Admin, can never land here. KMS needs no statement: the
#  secrets use the AWS managed key, which Secrets Manager uses on the
#  caller's behalf.
# ---------------------------------------------------------------------------

locals {
  secretshub_trust_role = var.secretshub_trust_role
  secretshub_prefix     = "MedCare-EHR-Telehealth"
}

resource "aws_iam_role_policy" "secretshub_sync_telehealth" {
  name = "${local.name}-sync-telehealth"
  role = local.secretshub_trust_role
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "SyncTheTelehealthSafeOnly"
      Effect = "Allow"
      Action = [
        "secretsmanager:CreateSecret",
        "secretsmanager:PutSecretValue",
        "secretsmanager:UpdateSecret",
        "secretsmanager:TagResource",
        "secretsmanager:DescribeSecret",
        "secretsmanager:GetSecretValue",
      ]
      Resource = "arn:aws:secretsmanager:${var.region}:${data.aws_caller_identity.current.account_id}:secret:${local.secretshub_prefix}*"
    }]
  })
}
