terraform {
  required_providers { aws = { source = "hashicorp/aws" } }
}

variable "cluster_id" { type = string }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "allowed_security_groups" { type = list(string), default = [] }
variable "node_type" { type = string, default = "cache.t3.medium" }
variable "num_cache_nodes" { type = number, default = 1 }

resource "aws_elasticache_cluster" "main" {
  cluster_id           = var.cluster_id
  engine               = "redis"
  node_type            = var.node_type
  num_cache_nodes      = var.num_cache_nodes
  port                 = 6379
  subnet_group_name    = "placeholder"
  security_group_ids   = var.allowed_security_groups
}

output "endpoint" { value = aws_elasticache_cluster.main.cache_nodes[0].address }
