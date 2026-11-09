# ---------------------------------------------------------------------------
#  The host's public entry point: Caddy on 443 (infra/host/edge-up.sh).
#
#    vault-nhi.<domain>  HashiCorp Vault, for Secrets Hub. Direct, not through
#                        CloudFront (CloudFront rejects Vault's LIST method).
#                        443 open to Secrets Hub's addresses: linux.tf.
#    api-nhi.<domain>    the origin of the API CloudFront distribution
#                        (../control/api.tf): the FHIR gateway now, the MCP
#                        server later. 443 open to CloudFront's origin-facing
#                        addresses only, here; Caddy also requires the secret
#                        origin header CloudFront adds, so someone else's
#                        CloudFront distribution cannot use this origin.
#
#  The prefix-list rule lives in its own security group: it counts as the
#  list's maximum size against the 60-rules-per-group quota, not as one rule.
#  The group is in the instance's own vpc_security_group_ids (linux.tf), not
#  a separate attachment: that list is authoritative, and the two would fight.
# ---------------------------------------------------------------------------

data "aws_ec2_managed_prefix_list" "cloudfront_origins" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_security_group" "cloudfront_origin" {
  name        = "${local.name}-cloudfront-origin"
  description = "443 from CloudFront origin-facing addresses only"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${local.name}-cloudfront-origin" }
}

resource "aws_vpc_security_group_ingress_rule" "cloudfront_https" {
  security_group_id = aws_security_group.cloudfront_origin.id
  description       = "HTTPS from CloudFront to Caddy (api-nhi)"
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront_origins.id
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

# The host reads the origin secret (created by the control stack) to give it
# to Caddy.
resource "aws_iam_role_policy" "linux_edge" {
  name = "read-edge-settings"
  role = aws_iam_role.linux.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "EdgeSettings"
      Effect   = "Allow"
      Action   = ["ssm:GetParameter"]
      Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter/${local.name}/edge/*"
    }]
  })
}
