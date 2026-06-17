terraform {
  required_providers { aws = { source = "hashicorp/aws" } }
}

variable "cluster_name" { type = string }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "node_group_size" { type = number, default = 3 }
variable "node_instance_type" { type = string, default = "m5.large" }

# Placeholder EKS cluster (structurally valid for terraform validate)
resource "aws_eks_cluster" "main" {
  name     = var.cluster_name
  role_arn = "arn:aws:iam::000000000000:role/eks-cluster-role"
  vpc_config {
    subnet_ids = var.subnet_ids
  }
  depends_on = []
}

output "cluster_name" { value = aws_eks_cluster.main.name }
output "oidc_provider_arn" { value = "arn:aws:iam::000000000000:oidc-provider/placeholder" }
output "oidc_provider_url" { value = "https://oidc.placeholder.region.eks.amazonaws.com" }
output "node_security_group_id" { value = "sg-placeholder" }
output "ingress_alb_dns" { value = "iac-drift-alb-placeholder.region.elb.amazonaws.com" }
output "ingress_alb_zone_id" { value = "Z1D633PJN98FTGW" }
