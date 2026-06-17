terraform {
  required_providers { aws = { source = "hashicorp/aws" } }
}

variable "identifier" { type = string }
variable "engine_version" { type = string, default = "15.4" }
variable "instance_class" { type = string, default = "db.t3.medium" }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "allowed_security_groups" { type = list(string), default = [] }
variable "allocated_storage" { type = number, default = 20 }
variable "max_allocated_storage" { type = number, default = 100 }
variable "multi_az" { type = bool, default = false }
variable "backup_retention" { type = number, default = 7 }
variable "deletion_protection" { type = bool, default = false }
variable "database_name" { type = string }
variable "master_username" { type = string }
variable "master_password" { type = string, sensitive = true }

resource "aws_db_instance" "main" {
  identifier              = var.identifier
  engine                  = "postgres"
  engine_version          = var.engine_version
  instance_class          = var.instance_class
  allocated_storage       = var.allocated_storage
  max_allocated_storage   = var.max_allocated_storage
  multi_az                = var.multi_az
  db_name                 = var.database_name
  username                = var.master_username
  password                = var.master_password
  db_subnet_group_name    = "placeholder"
  vpc_security_group_ids  = var.allowed_security_groups
  backup_retention_period = var.backup_retention
  deletion_protection     = var.deletion_protection
  skip_final_snapshot     = true
}

output "endpoint" { value = aws_db_instance.main.endpoint }
