# ---------------------------------------------------------------------------
#  The Linux host: k3s ("MedCare's cloud") and Docker ("MedCare's data
#  centre") on one t3a.large.
#
#  x86, not Graviton: the SWA server and agent images and HAPI FHIR must be
#  confirmed for arm64 before moving. Graviton would save about 20%.
#
#  An Elastic IP, because HashiCorp Vault's DNS name has to keep pointing at
#  this host: Secrets Hub reaches Vault by that name, and Let's Encrypt
#  renews the certificate through it. CloudFront cannot stand in for it --
#  it rejects Vault's LIST method, which Secrets Hub discovery depends on.
#
#  No SSH, no key pair. Shell access is SSM Session Manager, in the browser.
# ---------------------------------------------------------------------------

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_security_group" "linux" {
  name        = "${local.name}-linux"
  description = "Linux host: ACME on 80, Vault for Secrets Hub on 443, PostgreSQL from the connector"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${local.name}-linux" }
}

# Let's Encrypt validates on port 80 (HTTP-01), which must be open to the
# world. Caddy serves nothing else on it. TLS-ALPN-01 would need 443 open to
# the world, and 443 is reserved for Secrets Hub below.
resource "aws_vpc_security_group_ingress_rule" "acme" {
  security_group_id = aws_security_group.linux.id
  description       = "HTTP-01 certificate validation only"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 80
  to_port           = 80
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "vault_for_secretshub" {
  for_each          = toset(var.secretshub_cidrs)
  security_group_id = aws_security_group.linux.id
  description       = "HashiCorp Vault through Caddy, for Secrets Hub"
  cidr_ipv4         = each.value
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "linux_all" {
  security_group_id = aws_security_group.linux.id
  description       = "Tenant APIs, AWS APIs, package and image downloads"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# --- IAM ------------------------------------------------------------------

resource "aws_iam_role" "linux" {
  name        = "${local.name}-linux"
  description = "Linux host. SSM for the browser shell; read access to the demo bucket."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "linux_ssm" {
  role       = aws_iam_role.linux.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "linux_bucket" {
  name = "read-demo-bucket"
  role = aws_iam_role.linux.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "ReadArtifacts"
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:ListBucket"]
      Resource = ["arn:aws:s3:::${var.bucket}", "arn:aws:s3:::${var.bucket}/artifacts/*"]
    }]
  })
}

resource "aws_iam_instance_profile" "linux" {
  name = "${local.name}-linux"
  role = aws_iam_role.linux.name
}

# --- the host -------------------------------------------------------------

resource "aws_instance" "linux" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.linux_instance_type
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.linux.id, aws_security_group.cloudfront_origin.id]
  iam_instance_profile        = aws_iam_instance_profile.linux.name
  associate_public_ip_address = false # the Elastic IP below

  user_data = templatefile("${path.module}/linux-user-data.sh.tftpl", {
    k3s_version = var.k3s_version
    project     = var.project
  })

  root_block_device {
    volume_size           = var.linux_volume_gb
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
    # 2, not the default 1: pods and containers are one network hop from the
    # instance, and with a hop limit of 1 the IMDSv2 token request is dropped
    # silently, so every AWS SDK call fails with NoCredentialsError.
    http_put_response_hop_limit = 2
  }

  tags = { Name = "${local.name}-linux", Role = "linux" }

  # A newer Ubuntu image must not replace the host, and with it k3s, the SWA
  # server's registration and every database the demo has seeded.
  #
  # associate_public_ip_address: once the Elastic IP is attached, AWS reports
  # the instance as having a public address, the value no longer matches
  # false, and because it cannot change in place Terraform plans to REPLACE
  # the host. It is the Elastic IP either way, so the attribute is ignored.
  lifecycle {
    ignore_changes = [ami, user_data, associate_public_ip_address]
  }
}

resource "aws_eip" "linux" {
  instance = aws_instance.linux.id
  domain   = "vpc"
  tags     = { Name = "${local.name}-linux" }
}
