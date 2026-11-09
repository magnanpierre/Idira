# ---------------------------------------------------------------------------
#  Friday: the AWS issuer behind Secrets Manager's dynamic secrets.
#
#  The imaging export stops holding an AWS key. It authenticates as itself
#  (authn-iam, role medcare-week-imaging) and asks Secrets Manager for AWS
#  credentials; the issuer mints them on the spot by assuming the research
#  writer role, and they expire in 15 minutes.
#
#  The issuer needs ONE long-lived key, an IAM user's, kept in Secrets
#  Manager and nowhere a workload can read it. The SCP allows IAM users only
#  as medcare-week-*. The user can do exactly one thing: assume a writer
#  role. Each writer role can do what the Monday key it replaces could:
#    research-writer  imaging export: write to the research bucket
#    portal-writer    patient portal: read and write the documents bucket
#    ci-deployer      the CI pipeline (GitHub Actions): deploy to the
#                     documents bucket, as the Monday "CI admin" key could
#    telehealth-reader telehealth: read its own accounts, the copies Secrets Hub
#                     syncs (narrower than the Monday key, which also reads the
#                     secret a person created)
#    agent-bedrock    the prior-auth agent: invoke one Claude model on Bedrock
#
#  The key's copy here is for tenant/secretsmanager.py to load into Secrets
#  Manager. It is under /<project>/friday/, which the host role cannot read
#  (its policy covers /<project>/monday/* only).
# ---------------------------------------------------------------------------

resource "aws_iam_user" "issuer" {
  name = "${local.name}-issuer"
  tags = { Purpose = "Secrets Manager AWS issuer: assumes the research writer role only" }
}

resource "aws_iam_user_policy" "issuer" {
  name = "assume-research-writer"
  user = aws_iam_user.issuer.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "sts:AssumeRole"
      Resource = [aws_iam_role.research_writer.arn, aws_iam_role.portal_writer.arn, aws_iam_role.ci_deployer.arn, aws_iam_role.telehealth_reader.arn, aws_iam_role.agent_bedrock.arn]
    }]
  })
}

resource "aws_iam_access_key" "issuer" {
  user = aws_iam_user.issuer.name
}

resource "aws_ssm_parameter" "issuer_key" {
  name        = "/${local.name}/friday/issuer-key"
  description = "The Secrets Manager AWS issuer's IAM key, for tenant/secretsmanager.py to load"
  type        = "SecureString"
  value = jsonencode({
    aws_access_key_id     = aws_iam_access_key.issuer.id
    aws_secret_access_key = aws_iam_access_key.issuer.secret
  })
}

resource "aws_iam_role" "research_writer" {
  name                 = "${local.name}-research-writer"
  description          = "Minted by the Secrets Manager issuer for the imaging export: write to the research bucket."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = aws_iam_user.issuer.arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "research_writer" {
  name = "research-bucket"
  role = aws_iam_role.research_writer.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:PutObject", "s3:ListBucket"]
      Resource = [aws_s3_bucket.research.arn, "${aws_s3_bucket.research.arn}/*"]
    }]
  })
}

resource "aws_iam_role" "portal_writer" {
  name                 = "${local.name}-portal-writer"
  description          = "Minted by the Secrets Manager issuer for the patient portal: the documents bucket."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = aws_iam_user.issuer.arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "portal_writer" {
  name = "portal-bucket"
  role = aws_iam_role.portal_writer.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
      Resource = [aws_s3_bucket.portal.arn, "${aws_s3_bucket.portal.arn}/*"]
    }]
  })
}

resource "aws_iam_role" "ci_deployer" {
  name                 = "${local.name}-ci-deployer"
  description          = "Minted by the Secrets Manager issuer for the CI pipeline: deploy to the documents bucket."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = aws_iam_user.issuer.arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "ci_deployer" {
  name = "portal-bucket-deploy"
  role = aws_iam_role.ci_deployer.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:PutObject", "s3:ListBucket"]
      Resource = [aws_s3_bucket.portal.arn, "${aws_s3_bucket.portal.arn}/*"]
    }]
  })
}

resource "aws_iam_role" "telehealth_reader" {
  name                 = "${local.name}-telehealth-reader"
  description          = "Minted by the Secrets Manager issuer for telehealth: its accounts, synced by Secrets Hub."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = aws_iam_user.issuer.arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "telehealth_reader" {
  name = "telehealth-synced-secrets"
  role = aws_iam_role.telehealth_reader.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
      Resource = "arn:aws:secretsmanager:${var.region}:${data.aws_caller_identity.current.account_id}:secret:${local.secretshub_prefix}/*"
    }]
  })
}

resource "aws_iam_role" "agent_bedrock" {
  name                 = "${local.name}-agent-bedrock"
  description          = "Minted by the Secrets Manager issuer for the prior-auth agent: one Claude model on Bedrock."
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = aws_iam_user.issuer.arn }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "agent_bedrock" {
  name = "invoke-model"
  role = aws_iam_role.agent_bedrock.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = local.monday_keys["agent"].statements # the Monday key's scope, like for like
  })
}

output "research_writer_role_arn" {
  value = aws_iam_role.research_writer.arn
}
