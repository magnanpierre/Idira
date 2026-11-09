# ---------------------------------------------------------------------------
#  The status page's backend (apps/status) runs on the Linux host as an ordinary
#  user, and like any process there it uses the host role. What it needs that
#  the host did not have, and nothing else:
#
#  1. The sign-in code exchange's client secret.
#  2. One object: what the last deploy wrote about itself.
#  3. The reminders function's tags, for its credential_source. Never
#     GetFunctionConfiguration: that returns the secret on the today path.
#  4. The agent page's client for the Identity Broker.
# ---------------------------------------------------------------------------

resource "aws_iam_role_policy" "linux_status" {
  name = "status"
  role = aws_iam_role.linux.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # The app is a confidential client. Set by the operator, outside Terraform.
        Sid      = "OidcClientSecret"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter"]
        Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/${local.name}/identity/oidc-client-secret"
      },
      {
        Sid      = "LastDeploy"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.portal.arn}/deploys/latest.json"
      },
      {
        Sid      = "RemindersMode"
        Effect   = "Allow"
        Action   = ["lambda:ListTags"]
        Resource = aws_lambda_function.reminders.arn
      },
      {
        # The agent page's sign-in to the Identity Broker. Set by the operator,
        # outside Terraform, after registering (runbook/C5-broker.md).
        Sid      = "BrokerClient"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter"]
        Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/${local.name}/broker/client"
      },
    ]
  })
}
