# ---------------------------------------------------------------------------
#  The control page: a static page in a private S3 bucket, served by
#  CloudFront through origin access control. The bucket is never public.
#  config.json tells the page where its API is and how to sign in.
# ---------------------------------------------------------------------------

resource "aws_s3_bucket" "site" {
  bucket        = "${local.name}-control-${local.account}"
  force_destroy = true # holds only the generated page
}

resource "aws_s3_bucket_public_access_block" "site" {
  bucket                  = aws_s3_bucket.site.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "${local.name}-control"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

resource "aws_cloudfront_distribution" "site" {
  comment             = "${local.name} control page"
  enabled             = true
  default_root_object = "index.html"
  price_class         = "PriceClass_100"

  origin {
    origin_id                = "site"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  default_cache_behavior {
    target_origin_id       = "site"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.index.arn
    }
    # Uncached: the page is tiny, and a stale config.json after a change to
    # the sign-in settings would look like a broken sign-in.
    cache_policy_id = data.aws_cloudfront_cache_policy.disabled.id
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

resource "aws_s3_bucket_policy" "site" {
  bucket = aws_s3_bucket.site.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "CloudFrontReadsThePage"
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.site.arn}/*"
      Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.site.arn } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.site]
}

resource "aws_s3_object" "index" {
  bucket       = aws_s3_bucket.site.id
  key          = "index.html"
  source       = "${path.module}/../../../apps/control/static/index.html"
  etag         = filemd5("${path.module}/../../../apps/control/static/index.html")
  content_type = "text/html; charset=utf-8"
}

resource "aws_s3_object" "config" {
  bucket       = aws_s3_bucket.site.id
  key          = "config.json"
  content_type = "application/json"
  content = jsonencode({
    api                = aws_apigatewayv2_api.control.api_endpoint
    signin_configured  = local.signin_configured
    lambda_console_url = "https://${var.region}.console.aws.amazon.com/lambda/home?region=${var.region}#/functions/${aws_lambda_function.control.function_name}?tab=testing"
  })
}

# --- the status page ----------------------------------------------------------
# The status page beside the control page, at /console/. Its files are
# published by `make status-files` (a page change should not need an apply); this
# stack owns only its config.json. Its API is the status backend on the demo
# host, through the API distribution (/console-api/*); it signs in with the
# same Identity app.

resource "aws_cloudfront_function" "index" {
  name    = "${local.name}-index"
  runtime = "cloudfront-js-2.0"
  comment = "Directory paths and page addresses without .html (S3 behind OAC has no directory index)"
  publish = true
  code    = <<-JS
    function handler(event) {
      var r = event.request;
      if (r.uri.endsWith('/')) { r.uri += 'index.html'; return r; }
      var q = Object.keys(r.querystring).map(function (k) { return k + '=' + r.querystring[k].value; }).join('&');
      var moved = function (to) {
        return { statusCode: 301, statusDescription: 'Moved Permanently',
                 headers: { location: { value: to + (q ? '?' + q : '') } } };
      };
      // The pages' addresses have no .html; the objects on S3 do. An old link still works.
      var page = r.uri.match(/^(\/console\/(?:agent|today))(\.html)?$/);
      if (page) {
        if (page[2]) return moved(page[1]);
        r.uri += '.html';
        return r;
      }
      // No file extension: a directory typed without its slash. S3 would answer
      // AccessDenied, because there is no such object.
      if (r.uri.split('/').pop().indexOf('.') === -1) return moved(r.uri + '/');
      return r;
    }
  JS
}

resource "aws_s3_object" "console_config" {
  bucket       = aws_s3_bucket.site.id
  key          = "console/config.json"
  content_type = "application/json"
  content = jsonencode({
    api = "https://${aws_cloudfront_distribution.api.domain_name}/console-api"
  })
}
