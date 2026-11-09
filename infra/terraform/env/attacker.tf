# ---------------------------------------------------------------------------
#  Tuesday's attacker: a Lambda function in another region, outside MedCare's
#  network, that uses the clearinghouse key leaked in the "public" repository.
#
#  It reaches the clearinghouse only through its public address
#  (CloudFront -> Caddy, POST /clearinghouse/claims and nothing else). Its
#  execution role has no AWS permissions beyond its own logs. The host invokes
#  it, handing over the key it read from Gitea, so the key never passes
#  through the operator's machine. No function URL: the organisation's SCP
#  blocks them, and nothing but the host needs to call it.
# ---------------------------------------------------------------------------

provider "aws" {
  alias  = "attacker"
  region = "us-west-2"
  default_tags {
    tags = local.common_tags
  }
}

data "archive_file" "attacker" {
  type        = "zip"
  source_file = "${path.module}/../../../apps/lambdas/attacker/handler.py"
  output_path = "${path.module}/.build/attacker.zip"
}

resource "aws_iam_role" "attacker" {
  name        = "${local.name}-attacker"
  description = "Tuesday's outside attacker (Lambda, us-west-2). Logs only."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_cloudwatch_log_group" "attacker" {
  provider          = aws.attacker
  name              = "/aws/lambda/${local.name}-attacker"
  retention_in_days = 14
}

resource "aws_iam_role_policy" "attacker_logs" {
  name = "own-logs"
  role = aws_iam_role.attacker.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.attacker.arn}:*"
    }]
  })
}

resource "aws_lambda_function" "attacker" {
  provider         = aws.attacker
  function_name    = "${local.name}-attacker"
  description      = "Tuesday: an outsider using the leaked clearinghouse key"
  role             = aws_iam_role.attacker.arn
  runtime          = "python3.12"
  handler          = "handler.handler"
  filename         = data.archive_file.attacker.output_path
  source_code_hash = data.archive_file.attacker.output_base64sha256
  timeout          = 30

  environment {
    variables = {
      CLEARINGHOUSE_URL = "${data.terraform_remote_state.control.outputs.api_url}/clearinghouse"
    }
  }

  depends_on = [aws_cloudwatch_log_group.attacker]
}

resource "aws_iam_role_policy" "linux_invoke_attacker" {
  name = "invoke-attacker"
  role = aws_iam_role.linux.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.attacker.arn }]
  })
}

output "attacker_function" {
  value = "${aws_lambda_function.attacker.function_name} (us-west-2)"
}
