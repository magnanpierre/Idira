output "linux_instance_id" {
  value = aws_instance.linux.id
}

output "linux_public_ip" {
  description = "Point the Vault DNS name (an A record) at this address."
  value       = aws_eip.linux.public_ip
}

output "linux_private_ip" {
  description = "PostgreSQL's address for the Privilege Cloud accounts."
  value       = aws_instance.linux.private_ip
}

output "connector_instance_id" {
  value = var.deploy_connector ? aws_instance.connector[0].id : null
}

output "connector_password_parameter" {
  description = "Where the connector's Administrator password is, for Fleet Manager sign-in."
  value       = var.deploy_connector ? local.connector_password_parameter : null
}
