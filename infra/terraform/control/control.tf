# ---------------------------------------------------------------------------
#  The control function, its API, and the nightly stop that calls it.
#
#  The API has two kinds of route:
#    /auth/*         unauthenticated helpers for the sign-in flow
#    everything else JWT-authorised against Idira Identity, and published
#                    only once identity_client_id is set
# ---------------------------------------------------------------------------

data "archive_file" "control" {
  type        = "zip"
  source_file = "${path.module}/../../../apps/control/handler.py"
  output_path = "${path.module}/.build/control.zip"
}

resource "aws_iam_role" "control" {
  name        = "${local.name}-control"
  description = "Control function: start and stop the demo hosts."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "control_logs" {
  role       = aws_iam_role.control.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "control" {
  name = "start-stop"
  role = aws_iam_role.control.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "FindHosts"
        Effect   = "Allow"
        Action   = ["ec2:DescribeInstances"]
        Resource = "*"
      },
      {
        Sid      = "StartStopOnlyThisProjectsHosts"
        Effect   = "Allow"
        Action   = ["ec2:StartInstances", "ec2:StopInstances"]
        Resource = "arn:aws:ec2:${var.region}:${local.account}:instance/*"
        Condition = {
          StringEquals = { "aws:ResourceTag/Project" = var.project, "aws:ResourceTag/Stack" = "env" }
        }
      },
      {
        # Encrypted EBS volumes need this to start; the default aws/ebs key.
        Sid       = "StartEncryptedVolumes"
        Effect    = "Allow"
        Action    = ["kms:CreateGrant"]
        Resource  = "*"
        Condition = { Bool = { "kms:GrantIsForAWSResource" = "true" } }
      },
      {
        # The medcare_week OIDC app is a confidential client (the tenant
        # requires a secret): the sign-in's code exchange, here, adds it.
        # Set by the operator; never in Terraform state.
        Sid      = "OidcClientSecret"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter"]
        Resource = "arn:aws:ssm:${var.region}:${local.account}:parameter/${var.project}/identity/oidc-client-secret"
      },
    ]
  })
}

resource "aws_lambda_function" "control" {
  function_name    = "${local.name}-control"
  description      = "Start and stop the MedCare week demo hosts."
  role             = aws_iam_role.control.arn
  runtime          = "python3.12"
  handler          = "handler.handler"
  filename         = data.archive_file.control.output_path
  source_code_hash = data.archive_file.control.output_base64sha256
  timeout          = 30

  environment {
    variables = {
      PROJECT            = var.project
      IDENTITY_ISSUER    = var.identity_issuer
      IDENTITY_CLIENT_ID = var.identity_client_id
      REDIRECT_URI       = "https://${aws_cloudfront_distribution.site.domain_name}/"
      OIDC_SECRET_PARAM  = "/${var.project}/identity/oidc-client-secret"
    }
  }
}

resource "aws_cloudwatch_log_group" "control" {
  name              = "/aws/lambda/${aws_lambda_function.control.function_name}"
  retention_in_days = 30
}

# --- API ------------------------------------------------------------------
# HTTP API, not a Lambda function URL: function URLs are blocked by an
# organisation policy in some accounts, this one included.

resource "aws_apigatewayv2_api" "control" {
  name          = "${local.name}-control"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins = ["https://${aws_cloudfront_distribution.site.domain_name}"]
    allow_methods = ["GET", "POST"]
    allow_headers = ["authorization", "content-type"]
    max_age       = 300
  }
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.control.id
  name        = "$default"
  auto_deploy = true
}

resource "aws_apigatewayv2_integration" "control" {
  api_id                 = aws_apigatewayv2_api.control.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.control.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowControlApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.control.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.control.execution_arn}/*/*"
}

resource "aws_apigatewayv2_route" "auth" {
  for_each  = toset(["GET /auth/config", "POST /auth/token"])
  api_id    = aws_apigatewayv2_api.control.id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.control.id}"
}

locals {
  signin_configured = var.identity_client_id != ""
  button_routes     = ["GET /status", "POST /start", "POST /stop"]
}

resource "aws_apigatewayv2_authorizer" "identity" {
  count            = local.signin_configured ? 1 : 0
  api_id           = aws_apigatewayv2_api.control.id
  name             = "idira-identity"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]

  jwt_configuration {
    issuer   = var.identity_issuer
    audience = [var.identity_client_id]
  }
}

resource "aws_apigatewayv2_route" "buttons" {
  for_each           = local.signin_configured ? toset(local.button_routes) : toset([])
  api_id             = aws_apigatewayv2_api.control.id
  route_key          = each.value
  target             = "integrations/${aws_apigatewayv2_integration.control.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.identity[0].id
}

# --- nightly stop ---------------------------------------------------------
# Calls the same function with {"action": "stop"}. It lives here, not in the
# env stack, so it outlives Pack. There is deliberately no start schedule.

resource "aws_iam_role" "scheduler" {
  name        = "${local.name}-control-scheduler"
  description = "EventBridge Scheduler: invokes the control function for the nightly stop."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = local.account } }
    }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  name = "invoke-control"
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.control.arn
    }]
  })
}

resource "aws_scheduler_schedule" "nightly_stop" {
  name        = "${local.name}-nightly-stop"
  description = "Stops every MedCare week host. There is no matching start."

  flexible_time_window {
    mode = "OFF"
  }

  schedule_expression          = var.nightly_stop_cron
  schedule_expression_timezone = var.nightly_stop_timezone

  target {
    arn      = aws_lambda_function.control.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ action = "stop" })

    retry_policy {
      maximum_retry_attempts       = 3
      maximum_event_age_in_seconds = 3600
    }
  }
}
