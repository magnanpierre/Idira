# ---------------------------------------------------------------------------
#  Priya's laptop: a labelled demo stand-in, a Lambda function in another region
#  that uses the Monday imaging key copied off the data centre's host. It shows
#  that a long-lived AWS key works from anywhere.
#
#  Its execution role has no AWS permissions beyond its own logs: everything it
#  does, it does with the key it is handed. The host invokes it, reading the key
#  from its own credentials file, so the key never passes through the operator's
#  machine. No function URL: the organisation's SCP blocks them, and nothing but
#  the host needs to call it.
# ---------------------------------------------------------------------------

data "archive_file" "laptop" {
  type        = "zip"
  source_file = "${path.module}/../../../apps/lambdas/laptop/handler.py"
  output_path = "${path.module}/.build/laptop.zip"
}

resource "aws_iam_role" "laptop" {
  name        = "${local.name}-laptop"
  description = "Demo stand-in for a laptop holding a copied key (Lambda, us-west-2). Logs only."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_cloudwatch_log_group" "laptop" {
  provider          = aws.attacker
  name              = "/aws/lambda/${local.name}-laptop"
  retention_in_days = 14
}

resource "aws_iam_role_policy" "laptop_logs" {
  name = "own-logs"
  role = aws_iam_role.laptop.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.laptop.arn}:*"
    }]
  })
}

resource "aws_lambda_function" "laptop" {
  provider         = aws.attacker
  function_name    = "${local.name}-laptop"
  description      = "Demo stand-in: a laptop using a copied Monday AWS key"
  role             = aws_iam_role.laptop.arn
  runtime          = "python3.12"
  handler          = "handler.handler"
  filename         = data.archive_file.laptop.output_path
  source_code_hash = data.archive_file.laptop.output_base64sha256
  timeout          = 30

  environment {
    variables = {
      RESEARCH_BUCKET = aws_s3_bucket.research.id
    }
  }

  depends_on = [aws_cloudwatch_log_group.laptop]
}

resource "aws_iam_role_policy" "linux_invoke_laptop" {
  name = "invoke-laptop"
  role = aws_iam_role.linux.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.laptop.arn }]
  })
}
