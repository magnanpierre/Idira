# ---------------------------------------------------------------------------
#  Appointment reminders: MedCare's serverless workload, and the FHIR
#  gateway's client secret it uses.
#
#  The client secret is generated here and kept in Parameter Store under
#  /<project>/monday/, because on Monday it is handed out to several places:
#  the host gives it to the FHIR gateway (clinical-up.sh), and this stack
#  gives it to the Lambda's environment variables. Changing it means a new
#  apply and `make clinical`.
#
#  The function's execution role has no AWS permissions beyond its own logs.
#  Its fixed name matters for Friday: Secrets Manager's authn-iam identifies
#  a Lambda by "<account-id>/<role-name>".
#
#  No VPC: it reaches the clinical API through CloudFront, as any outside
#  caller must, and so needs no NAT gateway.
# ---------------------------------------------------------------------------

# The API distribution's address comes from the control stack's state, so it
# cannot drift from the real one.
data "terraform_remote_state" "control" {
  backend = "s3"
  config = {
    bucket = var.bucket
    key    = "control.tfstate"
    region = var.region
  }
}

resource "random_password" "fhir_client_secret" {
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "fhir_client_secret" {
  name        = "/${local.name}/monday/fhir-client-secret"
  description = "The FHIR gateway's client secret (Monday: handed to the gateway and the reminders Lambda)"
  type        = "SecureString"
  value       = random_password.fhir_client_secret.result
}

data "archive_file" "reminders" {
  type        = "zip"
  source_file = "${path.module}/../../../apps/lambdas/reminders/handler.py"
  output_path = "${path.module}/.build/reminders.zip"
}

resource "aws_iam_role" "reminders" {
  name        = "${local.name}-reminders"
  description = "Appointment reminders Lambda. Logs only; Friday it proves who it is to Secrets Manager (authn-iam)."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "reminders_logs" {
  name = "own-logs"
  role = aws_iam_role.reminders.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.reminders.arn}:*"
    }]
  })
}

resource "aws_cloudwatch_log_group" "reminders" {
  name              = "/aws/lambda/${local.name}-reminders"
  retention_in_days = 14
}

resource "aws_lambda_function" "reminders" {
  function_name    = "${local.name}-reminders"
  description      = "MedCare appointment reminders (serverless workload)"
  role             = aws_iam_role.reminders.arn
  runtime          = "python3.12"
  handler          = "handler.handler"
  filename         = data.archive_file.reminders.output_path
  source_code_hash = data.archive_file.reminders.output_base64sha256
  timeout          = 30

  # Monday puts the client secret in the environment, on purpose. Friday
  # takes it OUT: the function reads it from Secrets Manager as its execution
  # role (authn-iam), and its configuration holds nothing secret.
  environment {
    variables = merge(
      {
        CREDENTIAL_SOURCE = var.reminders_credential_source
        FHIR_API_URL      = data.terraform_remote_state.control.outputs.api_url
      },
      var.reminders_credential_source == "static" ? {
        FHIR_CLIENT_SECRET = random_password.fhir_client_secret.result
        } : {
        IDIRA_SECRETS_MANAGER_URL = var.secrets_manager_url
        IDIRA_AUTHENTICATOR       = local.name
        IDIRA_HOST                = "data/${local.name}/${data.aws_caller_identity.current.account_id}/${aws_iam_role.reminders.name}"
        FHIR_IDIRA_VARIABLE       = "data/${local.name}/clinical/fhir-client-secret"
      },
    )
  }

  # From the same variable as CREDENTIAL_SOURCE above. The status page reads
  # this tag, so it never needs the configuration that holds the secret.
  tags = {
    credential_source = var.reminders_credential_source
  }

  depends_on = [aws_cloudwatch_log_group.reminders]
}

# --- every 5 minutes ---------------------------------------------------------

resource "aws_iam_role" "reminders_schedule" {
  name        = "${local.name}-reminders-schedule"
  description = "EventBridge Scheduler: invokes the reminders Lambda."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "reminders_schedule" {
  name = "invoke-reminders"
  role = aws_iam_role.reminders_schedule.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.reminders.arn }]
  })
}

resource "aws_scheduler_schedule" "reminders" {
  name        = "${local.name}-reminders"
  description = "Runs the appointment reminders every 5 minutes"

  flexible_time_window {
    mode = "OFF"
  }
  schedule_expression = "rate(5 minutes)"

  target {
    arn      = aws_lambda_function.reminders.arn
    role_arn = aws_iam_role.reminders_schedule.arn
    retry_policy {
      maximum_retry_attempts = 0
    }
  }
}
