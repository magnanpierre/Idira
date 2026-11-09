variable "project" {
  description = "Name prefix and Project tag on every resource. The control page finds the hosts by it."
  type        = string
  default     = "medcare-week"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "availability_zone" {
  type    = string
  default = "us-east-1a"
}

variable "vpc_cidr" {
  type    = string
  default = "10.70.0.0/16"
}

variable "subnet_cidr" {
  type    = string
  default = "10.70.1.0/24"
}

variable "bucket" {
  description = "The demo's S3 bucket, created by scripts/bootstrap.sh. Holds state, synthetic patients and the SWA installation files."
  type        = string
}

# --- linux --------------------------------------------------------------

variable "linux_instance_type" {
  description = "8 GB holds k3s, the SWA server, HAPI FHIR and the data-centre containers by estimate (about 5.5 GB). Design spike S7 confirms it."
  type        = string
  default     = "t3a.large"
}

variable "linux_volume_gb" {
  type    = number
  default = 25
}

variable "k3s_version" {
  description = <<-EOT
    Exact k3s release. The SWA server supports Kubernetes 1.33 to 1.35 only.
    An exact version, not a channel: resolving a channel calls
    update.k3s.io, and on 2026-11-02 that service was unreachable and the
    first install failed. Pinned, every build gets the same Kubernetes.
  EOT
  type        = string
  default     = "v1.33.13+k3s2"
}

variable "secretshub_cidrs" {
  description = <<-EOT
    Sources allowed to reach HashiCorp Vault on 443, through Caddy. Secrets
    Hub (SaaS) connects from these. Set in config.env (SECRETSHUB_CIDRS): the two addresses in the
    Secrets Hub trust role's condition; confirm they are also the source of
    Secrets Hub's Vault connections before relying on them.
  EOT
  type        = list(string)
}

# --- connector ----------------------------------------------------------

variable "deploy_connector" {
  description = "The Windows Privilege Cloud connector host. Only Scenario 3 needs it; it is half the running cost."
  type        = bool
  default     = true
}

variable "connector_instance_type" {
  description = "The connector installer refuses less than 8 GB, so t3.medium fails after the install has started."
  type        = string
  default     = "t3.large"
}

variable "connector_volume_gb" {
  description = "Windows Server 2022 needs 30 GB, the AMI's own minimum."
  type        = number
  default     = 30
}

# --- idle stop ----------------------------------------------------------

variable "idle_stop_minutes" {
  description = "Stop a host after this many minutes of low CPU. 0 disables the idle stop."
  type        = number
  default     = 60
}

variable "idle_cpu_percent" {
  type    = number
  default = 2
}

variable "agent_model" {
  description = <<-EOT
    Bedrock inference profile the prior-auth agent uses. Claude Sonnet 4.6 is
    the newest Claude model this account may invoke (2026-11-03): Sonnet 5.5,
    Sonnet 5 and Haiku 5.5 are listed but refused until model access is granted.
  EOT
  type        = string
  default     = "us.anthropic.claude-sonnet-4-6"
}

# --- Monday / Friday ----------------------------------------------------

variable "reminders_credential_source" {
  description = "static (Monday: the FHIR client secret in the Lambda's environment) or idira (Friday: fetched from Secrets Manager with authn-iam)."
  type        = string
  default     = "static"
  validation {
    condition     = contains(["static", "idira"], var.reminders_credential_source)
    error_message = "static or idira."
  }
}

variable "secrets_manager_url" {
  description = "Idira Secrets Manager's API address (from the tenant subdomain)."
  type        = string
  default     = ""
}

variable "secretshub_trust_role" {
  description = "Name of the Secrets Hub trust role that Idira's onboarding template created in this account."
  type        = string
}
