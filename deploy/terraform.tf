terraform {
  required_providers { aws = { source = "hashicorp/aws", version = "~> 5.40" } }
  backend "s3" { bucket = "iac-drift-tfstate"; key = "platform/terraform.tfstate"; region = "us-east-1"; dynamodb_table = "iac-drift-tflock" }
}
provider "aws" { region = var.aws_region }
variable "aws_region" { default = "us-east-1" }
variable "environment" { default = "production" }
variable "vpc_cidr" { default = "10.100.0.0/16" }

module "networking" { source = "./modules/networking"; vpc_cidr = var.vpc_cidr; environment = var.environment }
module "eks" { source = "./modules/eks"; cluster_name = "iac-drift-${var.environment}"; vpc_id = module.networking.vpc_id; subnet_ids = module.networking.private_subnet_ids; node_group_size = 3 }
module "postgres" { source = "./modules/postgres"; identifier = "iac-drift-${var.environment}"; vpc_id = module.networking.vpc_id; subnet_ids = module.networking.private_subnet_ids; allowed_security_groups = [module.eks.node_security_group_id]; allocated_storage = 100; multi_az = true; backup_retention = 30 }
module "redis" { source = "./modules/redis"; cluster_id = "iac-drift-${var.environment}"; vpc_id = module.networking.vpc_id; subnet_ids = module.networking.private_subnet_ids; allowed_security_groups = [module.eks.node_security_group_id] }

resource "aws_iam_role" "iac_drift_irsa" {
  name = "IacDriftK8sRole"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Federated = module.eks.oidc_provider_arn }, Action = "sts:AssumeRoleWithWebIdentity" }]
  })
}

output "cluster_name" { value = module.eks.cluster_name }
output "platform_url" { value = "https://iac-drift.example.com" }
