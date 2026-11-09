variable "project" {
  type    = string
  default = "medcare-week"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "bucket" {
  description = "The demo's S3 bucket (state and artifacts), created by scripts/bootstrap.sh."
  type        = string
}

# --- sign-in --------------------------------------------------------------

variable "identity_issuer" {
  description = <<-EOT
    The Idira Identity tenant's OIDC issuer, for example
    https://abc1234.id.cyberark.cloud. The control page's buttons accept only
    tokens it issued. Check the exact value, including any trailing slash, in
    <issuer>/.well-known/openid-configuration: API Gateway compares it
    character for character.
  EOT
  type        = string
}

variable "identity_client_id" {
  description = <<-EOT
    Client ID of the OIDC web app in Idira Identity that the control page signs
    in with. Leave empty until that app exists: the buttons are then not
    published at all, and the hosts can be started and stopped only from the
    AWS console (Lambda → medcare-week-control → Test).
  EOT
  type        = string
  default     = ""
}

# --- nightly stop ---------------------------------------------------------

variable "nightly_stop_cron" {
  description = "EventBridge Scheduler expression for the nightly stop. There is deliberately no start schedule."
  type        = string
  default     = "cron(0 20 * * ? *)"
}

variable "nightly_stop_timezone" {
  type    = string
  default = "America/Chicago"
}
