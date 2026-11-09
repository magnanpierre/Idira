output "control_page_url" {
  value = "https://${aws_cloudfront_distribution.site.domain_name}/"
}

output "signin_redirect_uri" {
  description = "Register this exact value as the redirect URI on the Idira Identity OIDC app."
  value       = "https://${aws_cloudfront_distribution.site.domain_name}/"
}

output "control_function" {
  value = aws_lambda_function.control.function_name
}
