# ---------------------------------------------------------------------------
#  The Windows host for the Privilege Cloud connector. CPM, the component that
#  logs in to PostgreSQL and changes a password, runs only on Windows.
#
#  Same subnet as the Linux host, so CPM reaches PostgreSQL by private
#  address. An instance cannot reliably reach another instance's Elastic IP
#  from inside the same VPC.
#
#  No key pair, no RDP rule. The desktop opens in SSM Fleet Manager, in the
#  browser. The Administrator password is set to a random value at first boot
#  and stored as a SecureString in SSM Parameter Store, where an operator
#  reads it in the AWS console -- never on a laptop.
#
#  A public address (auto-assigned, billed only while running) gives it
#  outbound internet for the connector's registration and downloads, without
#  a NAT gateway. It accepts no inbound traffic at all.
# ---------------------------------------------------------------------------

locals {
  connector_password_parameter = "/${var.project}/connector/administrator-password"
}

data "aws_ami" "windows" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["Windows_Server-2022-English-Full-Base-*"]
  }
}

resource "aws_security_group" "connector" {
  count       = var.deploy_connector ? 1 : 0
  name        = "${local.name}-connector"
  description = "Privilege Cloud connector: no inbound, outbound only"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${local.name}-connector" }
}

resource "aws_vpc_security_group_egress_rule" "connector_all" {
  count             = var.deploy_connector ? 1 : 0
  security_group_id = aws_security_group.connector[0].id
  description       = "Tenant registration, installer download, Windows Update, PostgreSQL"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# By security group, not by address: the rule survives the connector being
# replaced, and it reads as what it means.
resource "aws_vpc_security_group_ingress_rule" "postgres_from_connector" {
  count                        = var.deploy_connector ? 1 : 0
  security_group_id            = aws_security_group.linux.id
  description                  = "PostgreSQL from the Privilege Cloud connector (CPM)"
  referenced_security_group_id = aws_security_group.connector[0].id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}

resource "aws_iam_role" "connector" {
  count       = var.deploy_connector ? 1 : 0
  name        = "${local.name}-connector"
  description = "Connector host. SSM for Fleet Manager; writes its own Administrator password, nothing else."
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "connector_ssm" {
  count      = var.deploy_connector ? 1 : 0
  role       = aws_iam_role.connector[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "connector_password" {
  count = var.deploy_connector ? 1 : 0
  name  = "write-own-password"
  role  = aws_iam_role.connector[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "WriteOwnAdministratorPassword"
      Effect   = "Allow"
      Action   = ["ssm:PutParameter"]
      Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter${local.connector_password_parameter}"
    }]
  })
}

resource "aws_iam_instance_profile" "connector" {
  count = var.deploy_connector ? 1 : 0
  name  = "${local.name}-connector"
  role  = aws_iam_role.connector[0].name
}

resource "aws_instance" "connector" {
  count                       = var.deploy_connector ? 1 : 0
  ami                         = data.aws_ami.windows.id
  instance_type               = var.connector_instance_type
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.connector[0].id]
  iam_instance_profile        = aws_iam_instance_profile.connector[0].name
  associate_public_ip_address = true

  user_data = templatefile("${path.module}/connector-user-data.ps1.tftpl", {
    region    = var.region
    parameter = local.connector_password_parameter
  })

  root_block_device {
    volume_size           = var.connector_volume_gb
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  tags = { Name = "${local.name}-connector", Role = "connector" }

  # A newer Windows image must not replace the host: the connector install
  # and its registration with the tenant go with it.
  lifecycle {
    # associate_public_ip_address reads false while the instance is stopped
    # (AWS releases an auto-assigned address), which would plan a
    # REPLACEMENT: a new host and a lost connector registration.
    ignore_changes = [ami, user_data, associate_public_ip_address]
  }
}
