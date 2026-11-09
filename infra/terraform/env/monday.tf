# ---------------------------------------------------------------------------
#  Monday's AWS credentials: real long-lived access keys, created on purpose.
#
#  The "without" half of Thursday needs a stolen key to really work from
#  anywhere. So each workload that uses AWS gets an IAM user with an access
#  key, the way such keys exist in real estates -- but each key is scoped to
#  ONE demo bucket or ONE secret, so a leak of the demo's own keys exposes
#  nothing beyond the demo. Pack removes all of it.
#
#    portal      read/write the portal documents bucket
#    telehealth  read the telehealth database secret in AWS Secrets Manager
#    imaging     write to the research bucket (its key is also "on Priya's laptop")
#    agent       invoke one Claude model on Bedrock
#    ci          the story calls it the CI admin key; it can only deploy to
#                the portal bucket. A genuine admin key in a lab account is
#                a real risk if it leaks.
#
#  The keys travel to the host in SSM Parameter Store (SecureString, free
#  standard tier, /<project>/monday/...), which only the host's role can read;
#  host scripts then hand them to the workloads as Kubernetes Secrets and
#  files. The secret halves are in Terraform state, which is in the private,
#  encrypted state bucket.
# ---------------------------------------------------------------------------

resource "aws_s3_bucket" "portal" {
  bucket        = "${local.name}-portal-${data.aws_caller_identity.current.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket" "research" {
  bucket        = "${local.name}-research-${data.aws_caller_identity.current.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "monday" {
  for_each                = { portal = aws_s3_bucket.portal.id, research = aws_s3_bucket.research.id }
  bucket                  = each.value
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Telehealth's database credential lives in AWS Secrets Manager: telehealth is
# the cloud-native app that stays on its cloud's own store. On Monday a person
# put it there; on Friday Secrets Hub keeps it in step with the PAM safe.
resource "random_password" "telehealth_db" {
  length  = 32
  special = false # CPM-friendly later: Privilege Cloud's PostgreSQL platform forbids punctuation
}

resource "aws_secretsmanager_secret" "telehealth_db" {
  name                    = "${local.name}/telehealth/db"
  tags                    = { Owner = "cloud-team" }
  description             = "Telehealth's EHR database credential (Monday: written by a person, read with a static key)"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "telehealth_db" {
  secret_id = aws_secretsmanager_secret.telehealth_db.id
  secret_string = jsonencode({
    host     = aws_instance.linux.private_ip
    port     = 5432
    dbname   = "ehr"
    username = "svc_tele"
    password = random_password.telehealth_db.result
  })
}

# --- the keys ----------------------------------------------------------------

locals {
  monday_keys = {
    portal = {
      description = "Patient portal: documents bucket"
      statements = [{
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
        Resource = [aws_s3_bucket.portal.arn, "${aws_s3_bucket.portal.arn}/*"]
      }]
    }
    telehealth = {
      description = "Telehealth: its database secret in AWS Secrets Manager"
      statements = [{
        Effect = "Allow"
        Action = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
        Resource = [
          aws_secretsmanager_secret.telehealth_db.arn,
          # Wednesday: the PAM accounts Secrets Hub syncs from the
          # MedCare-EHR-Telehealth safe (secretshub.tf), same reader.
          "arn:aws:secretsmanager:${var.region}:${data.aws_caller_identity.current.account_id}:secret:${local.secretshub_prefix}/*",
        ]
      }]
    }
    imaging = {
      description = "Imaging export: research bucket"
      statements = [{
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:ListBucket"]
        Resource = [aws_s3_bucket.research.arn, "${aws_s3_bucket.research.arn}/*"]
      }]
    }
    agent = {
      description = "Prior-auth agent: invoke one Claude model on Bedrock"
      statements = [{
        Effect = "Allow"
        Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        Resource = [
          "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.current.account_id}:inference-profile/${var.agent_model}",
          # A cross-region inference profile routes to the model in several US regions.
          "arn:aws:bedrock:*::foundation-model/${replace(var.agent_model, "us.", "")}*",
        ]
      }]
    }
    ci = {
      description = "CI pipeline - the CI admin key in the story - deploys to the portal bucket only"
      statements = [{
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:ListBucket"]
        Resource = [aws_s3_bucket.portal.arn, "${aws_s3_bucket.portal.arn}/*"]
      }]
    }
  }
}

resource "aws_iam_user" "monday" {
  for_each = local.monday_keys
  name     = "${local.name}-monday-${each.key}"
  # IAM tag values allow only letters, digits, spaces and _ . : / = + - @
  tags = { Purpose = "Monday static key: ${each.value.description}" }
}

resource "aws_iam_user_policy" "monday" {
  for_each = local.monday_keys
  name     = "scoped-to-demo"
  user     = aws_iam_user.monday[each.key].name
  policy   = jsonencode({ Version = "2012-10-17", Statement = each.value.statements })
}

resource "aws_iam_access_key" "monday" {
  for_each = local.monday_keys
  user     = aws_iam_user.monday[each.key].name

  # `make c3-key-off` disables the imaging key on stage. An apply must not
  # quietly turn it back on: `make c3-key-on` and `make today` do that.
  lifecycle {
    ignore_changes = [status]
  }
}

resource "aws_ssm_parameter" "monday_key" {
  for_each = local.monday_keys
  name     = "/${local.name}/monday/aws-key/${each.key}"
  type     = "SecureString"
  value = jsonencode({
    aws_access_key_id     = aws_iam_access_key.monday[each.key].id
    aws_secret_access_key = aws_iam_access_key.monday[each.key].secret
  })
}

# The host reads the Monday keys, to hand them to the workloads, and the
# telehealth secret, to create the matching database role.
resource "aws_iam_role_policy" "linux_monday" {
  name = "read-monday-credentials"
  role = aws_iam_role.linux.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "MondayKeys"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter", "ssm:GetParametersByPath"]
        Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/${local.name}/monday/*"
      },
      {
        Sid      = "TelehealthSecret"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = [aws_secretsmanager_secret.telehealth_db.arn]
      },
    ]
  })
}

output "monday" {
  value = {
    portal_bucket     = aws_s3_bucket.portal.bucket
    research_bucket   = aws_s3_bucket.research.bucket
    telehealth_secret = aws_secretsmanager_secret.telehealth_db.name
    key_users         = [for u in aws_iam_user.monday : u.name]
  }
}
