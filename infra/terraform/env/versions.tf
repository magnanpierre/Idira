# ---------------------------------------------------------------------------
#  The environment stack: everything Pack deletes and Unpack recreates.
#
#  Its sibling, ../control, holds what must survive Pack: the control page
#  and the nightly stop. Separate states mean a Pack can never delete the
#  Start button.
#
#  Deployed from the operator's machine (`make unpack`, `make pack`). State
#  lives in S3, in the bucket scripts/bootstrap.sh creates:
#    terraform init -backend-config=../backend.hcl -backend-config="key=env.tfstate"
# ---------------------------------------------------------------------------

terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.80" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
    archive = { source = "hashicorp/archive", version = "~> 2.6" }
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
  name = var.project
  common_tags = {
    Project   = var.project
    Stack     = "env"
    ManagedBy = "terraform"
    DataClass = "synthetic-only"
  }
}
