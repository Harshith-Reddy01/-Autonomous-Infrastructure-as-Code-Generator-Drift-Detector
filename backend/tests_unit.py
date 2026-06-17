"""Unit tests - no external services required."""
from __future__ import annotations

import pytest

from hcl_ast import deduplicate, _check_semantic_equivalence, _normalize_sg_rules, _classify_severity
from generators.pulumi_generator import generate_pulumi_program, _to_camel_case
from drift import _infer_root_cause
from llm import _parse_json_response
from db import ResourceType
from services.cost_estimator import _parse_infracost


class TestHCLAST:
    def test_deduplicate_removes_dupes(self):
        ast = {"resource": [{"aws_vpc": {"main": {"cidr_block": "10.0.0.0/16"}}}, {"aws_vpc": {"main": {"cidr_block": "10.0.0.0/16"}}}, {"aws_vpc": {"other": {"cidr_block": "10.1.0.0/16"}}}]}
        result = deduplicate(ast)
        assert len(result["resource"]) == 2

    def test_promote_variables_extracts_cidrs(self):
        from hcl_ast import promote_variables
        ast = {"resource": [{"aws_subnet": {"public": {"cidr_block": "10.0.1.0/24", "vpc_id": "vpc-12345"}}}]}
        result = promote_variables(ast)
        assert any("cidr_block" in str(v) for v in result.get("variable", []))


class TestSemanticEquivalence:
    def test_cidr_equivalence(self):
        assert _check_semantic_equivalence("cidr_block", "10.0.0.0/16", "10.0.0.0/16")

    def test_cidr_canonicalization(self):
        assert _check_semantic_equivalence("cidr_block", "10.0.0.0/16", "10.0.0.5/16")

    def test_zero_zero_zero_zero_equals_all(self):
        assert _check_semantic_equivalence("cidr_ip", "0.0.0.0/0", "all")
        assert _check_semantic_equivalence("cidr_ip", "all", "0.0.0.0/0")

    def test_sg_rule_ordering(self):
        rules_a = [{"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80, "IpRanges": [{"CidrIp": "10.0.0.0/8"}]}, {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]
        rules_b = [{"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}, {"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80, "IpRanges": [{"CidrIp": "10.0.0.0/8"}]}]
        assert _normalize_sg_rules(rules_a) == _normalize_sg_rules(rules_b)

    def test_tag_case_insensitive(self):
        assert _check_semantic_equivalence("tags", {"Name": "web"}, {"name": "web"})

    def test_non_equivalent(self):
        assert not _check_semantic_equivalence("cidr_block", "10.0.0.0/16", "10.1.0.0/16")


class TestSeverityClassification:
    def test_security_group_is_security(self):
        assert _classify_severity("ip_permissions", ResourceType.SECURITY_GROUP, {}, {}).value == "security"

    def test_s3_public_is_security(self):
        assert _classify_severity("public_access", ResourceType.S3_BUCKET, False, True).value == "security"

    def test_instance_type_is_functional(self):
        assert _classify_severity("instance_type", ResourceType.EC2_INSTANCE, "t3.micro", "t3.large").value == "functional"

    def test_tag_is_cosmetic(self):
        assert _classify_severity("tags", ResourceType.EC2_INSTANCE, {}, {}).value == "cosmetic"

    def test_encryption_is_security(self):
        assert _classify_severity("encryption", ResourceType.RDS_INSTANCE, False, True).value == "security"


class TestPulumiGenerator:
    def test_to_camel_case(self):
        assert _to_camel_case("my-vpc-01") == "myVpc01"

    def test_generates_aws(self):
        code = generate_pulumi_program([{"type": "aws_vpc", "name": "main", "attributes": {"cidr_block": "10.0.0.0/16"}}], provider="aws")
        assert "aws.ec2.Vpc" in code
        assert "main" in code
        assert "cidrBlock" in code

    def test_generates_azure(self):
        code = generate_pulumi_program([{"type": "azurerm_virtual_network", "name": "vnet", "attributes": {"address_space": ["10.0.0.0/16"]}}], provider="azure")
        assert "azure.network.VirtualNetwork" in code

    def test_generates_gcp(self):
        code = generate_pulumi_program([{"type": "google_compute_network", "name": "net", "attributes": {}}], provider="gcp")
        assert "gcp.compute.Network" in code

    def test_skips_unknown(self):
        code = generate_pulumi_program([{"type": "unknown_thing", "name": "x", "attributes": {}}, {"type": "aws_vpc", "name": "v", "attributes": {}}], provider="aws")
        assert "unknown_thing" not in code
        assert "aws.ec2.Vpc" in code


class TestRootCause:
    def test_iam_change(self):
        assert "iam" in _infer_root_cause("policy_document", {}, {})

    def test_subnet_change(self):
        cause = _infer_root_cause("subnet_id", "s1", "s2")
        assert "automation" in cause or "competing" in cause


class TestLLMParsing:
    def test_parse_json(self):
        text = '{"summary": "test", "risk": "LOW", "recommendations": ["a"]}'
        result = _parse_json_response(text)
        assert result["summary"] == "test"

    def test_parse_markdown(self):
        text = '```json\n{"summary": "x"}\n```'
        result = _parse_json_response(text)
        assert result["summary"] == "x"

    def test_parse_invalid(self):
        result = _parse_json_response("not json")
        assert "summary" in result


class TestInfracostParser:
    def test_parse_basic(self):
        result = _parse_infracost({"diffTotalMonthlyCost": "$50.00", "priorTotalMonthlyCost": "$100.00", "totalMonthlyCost": "$150.00", "resources": [{"name": "vpc", "monthlyCost": "$10.00"}]})
        assert result["monthly_delta"] == 50.0
        assert result["current_monthly"] == 100.0
        assert result["projected_monthly"] == 150.0
        assert result["breakdown"]["vpc"] == 10.0

    def test_parse_empty(self):
        result = _parse_infracost({})
        assert result["monthly_delta"] == 0.0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
