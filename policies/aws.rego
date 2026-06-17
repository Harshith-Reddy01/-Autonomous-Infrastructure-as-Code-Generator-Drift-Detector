package iac.aws.violation

deny contains msg if {
    r := input.resources[_]
    r.type == "aws_s3_bucket"
    r.attributes.acl == "public-read"
    msg := sprintf("S3 bucket '%s' is public", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "aws_s3_bucket"
    not r.attributes.server_side_encryption_configuration
    msg := sprintf("S3 bucket '%s' must be encrypted", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "aws_instance"
    r.attributes.metadata_options.http_tokens != "required"
    msg := sprintf("EC2 '%s' requires IMDSv2", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "aws_db_instance"
    r.attributes.storage_encrypted != true
    msg := sprintf("RDS '%s' must be encrypted", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "aws_db_instance"
    r.attributes.publicly_accessible == true
    msg := sprintf("RDS '%s' is publicly accessible (CRITICAL)", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "aws_security_group"
    rule := r.attributes.ingress[_]
    rule.from_port <= 22
    rule.to_port >= 22
    rule.cidr_blocks[_] == "0.0.0.0/0"
    msg := sprintf("SG '%s' allows SSH from 0.0.0.0/0", [r.name])
}
