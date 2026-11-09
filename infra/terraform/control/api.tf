# ---------------------------------------------------------------------------
#  The API distribution: the public HTTPS front for services on the host that
#  callers outside it need -- the FHIR gateway (for the appointment-reminder
#  Lambda) now, the MCP server (for the Identity Broker) later.
#
#  It lives in the control stack because its origin is a DNS name, not an
#  instance: Pack and Unpack never wait on CloudFront.
#
#  Protection, in layers (the AWS origin-protection pattern):
#    1. the host accepts 443 for this name only from CloudFront's
#       origin-facing addresses (env stack, edge.tf)
#    2. CloudFront adds a secret header; Caddy refuses requests without it,
#       so another CloudFront distribution cannot use the origin
#    3. TLS on both hops: viewer -> CloudFront, and CloudFront -> Caddy with
#       Caddy's Let's Encrypt certificate for the origin name
#    4. every service still authenticates every request itself (the FHIR
#       client secret; the Identity Broker's per-person policies)
#  The secret header travels to the host in Parameter Store, never in git.
# ---------------------------------------------------------------------------

variable "api_origin_domain" {
  description = "DNS name of the host's API entry point (an A record for the host's Elastic IP)."
  type        = string
}

resource "random_password" "origin_token" {
  length  = 40
  special = false
}

resource "aws_ssm_parameter" "origin_token" {
  name        = "/${local.name}/edge/origin-token"
  description = "Secret header CloudFront adds on the way to the host; Caddy requires it"
  type        = "SecureString"
  value       = random_password.origin_token.result
}

data "aws_cloudfront_origin_request_policy" "all_viewer_except_host" {
  name = "Managed-AllViewerExceptHostHeader"
}

resource "aws_cloudfront_distribution" "api" {
  comment     = "${local.name} API: FHIR gateway, MCP server"
  enabled     = true
  price_class = "PriceClass_100"

  origin {
    origin_id   = "host"
    domain_name = var.api_origin_domain

    custom_origin_config {
      http_port                = 80
      https_port               = 443
      origin_protocol_policy   = "https-only"
      origin_ssl_protocols     = ["TLSv1.2"]
      origin_read_timeout      = 60
      origin_keepalive_timeout = 5
    }

    custom_header {
      name  = "X-Origin-Token"
      value = random_password.origin_token.result
    }
  }

  default_cache_behavior {
    target_origin_id       = "host"
    viewer_protocol_policy = "https-only"
    allowed_methods        = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods         = ["GET", "HEAD"]
    # Nothing here may be cached: answers depend on who asks.
    cache_policy_id = data.aws_cloudfront_cache_policy.disabled.id
    # Every viewer header (Authorization included) but not Host: CloudFront
    # sends the origin's own name, which is what Caddy's certificate is for.
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer_except_host.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

output "api_url" {
  value = "https://${aws_cloudfront_distribution.api.domain_name}"
}
