# ---------------------------------------------------------------------------
#  The control stack: what must survive Pack. The control page and its API,
#  and the nightly stop.
#
#  Deployed from the operator's machine: `make bootstrap` the first time,
#  `make control` after a change to the control page. State in S3:
#    terraform init -backend-config=../backend.hcl -backend-config="key=control.tfstate"
# ---------------------------------------------------------------------------

terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.80" }
    archive = { source = "hashicorp/archive", version = "~> 2.6" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
  }

  backend "s3" {}
}

provider "aws" {
  region = var.region
  default_tags {
    tags = local.common_tags
  }
}

data "aws_caller_identity" "current" {}

locals {
  name    = var.project
  account = data.aws_caller_identity.current.account_id
  common_tags = {
    Project   = var.project
    Stack     = "control"
    ManagedBy = "terraform"
    DataClass = "synthetic-only"
  }
}
