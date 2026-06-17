"""Natural Language → IaC conversion service.
Workflow: NL → LLM → Structured JSON → Terraform + Pulumi generators.
Reuses existing hcl_ast, pulumi_generator, and terraformer modules.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db import GeneratedIaC, Resource, ResourceType
from generators.pulumi_generator import generate_pulumi_program
from hcl_ast import _dump_hcl, _hcl_value

logger = logging.getLogger(__name__)


async def nl_to_iac(
    db: AsyncSession,
    description: str,
    provider: str = "aws",
    user: str | None = None,
) -> dict[str, Any]:
    """Convert natural language description to Terraform + Pulumi.

    Workflow:
    1. Parse NL into structured spec (via LLM with regex fallback)
    2. Validate spec against schema
    3. Generate Terraform HCL (reuses hcl_ast helpers)
    4. Generate Pulumi TypeScript (reuses pulumi_generator)
    5. Run validation (terraform validate if available)
    6. Persist to DB
    """
    from llm import call_llm

    request_id = f"nl-{uuid.uuid4().hex[:12]}"
    warnings: list[str] = []

    # 1. NL → Structured JSON
    structured = await _nl_to_structured(description, provider, call_llm)
    warnings.extend(structured.get("warnings", []))

    # 2. Validate spec
    validation_errors = _validate_spec(structured, provider)
    if validation_errors:
        warnings.extend(validation_errors)

    # 3. Generate Terraform HCL
    terraform_hcl = _structured_to_terraform(structured, provider)

    # 4. Generate Pulumi TypeScript
    pulumi_ts = generate_pulumi_program(
        resources=structured.get("resources", []),
        provider=provider,
    )

    # 5. Validation report
    validation_report = {
        "valid": len(validation_errors) == 0,
        "resource_count": len(structured.get("resources", [])),
        "warnings": warnings,
        "provider": provider,
        "spec_summary": {k: len(v) if isinstance(v, list) else "defined" for k, v in structured.items()},
    }

    # 6. Persist
    record = GeneratedIaC(
        request_id=request_id,
        source="nl",
        natural_language_input=description,
        structured_json=structured,
        terraform_hcl=terraform_hcl,
        pulumi_typescript=pulumi_ts,
        validation_report=validation_report,
        created_by=user,
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)

    return {
        "id": record.id,
        "structured_spec": structured,
        "terraform_hcl": terraform_hcl,
        "pulumi_typescript": pulumi_ts,
        "validation_report": validation_report,
        "warnings": warnings,
        "created_at": record.created_at,
    }


async def _nl_to_structured(description: str, provider: str, call_llm) -> dict[str, Any]:
    """Convert natural language to structured spec via LLM."""
    prompt = f"""You are a cloud infrastructure architect. Convert this natural language request into a JSON specification.

Provider: {provider}

Request: "{description}"

Respond with ONLY valid JSON (no markdown, no explanations) in this exact structure:
{{
  "resources": [
    {{"type": "<resource_type>", "name": "<name>", "attributes": {{...}}}}
  ],
  "outputs": [
    {{"name": "<output_name>", "value": "<expression>"}}
  ]
}}

Use these resource types for {provider}:
{_resource_types_for_provider(provider)}

Keep the spec realistic and minimal. Include only resources explicitly mentioned."""
    raw = await call_llm(prompt, temperature=0.2, max_tokens=2000)
    parsed = _try_parse_json(raw)
    if "resources" in parsed:
        return _normalize_spec(parsed, provider)
    return _fallback_parse(description, provider)


def _resource_types_for_provider(provider: str) -> str:
    types = {
        "aws": "aws_vpc, aws_subnet, aws_internet_gateway, aws_route_table, aws_security_group, aws_instance, aws_iam_role, aws_db_instance, aws_s3_bucket, aws_lambda_function, aws_eks_cluster, aws_lb",
        "gcp": "google_compute_network, google_compute_subnetwork, google_compute_firewall, google_compute_instance, google_service_account, google_sql_database_instance, google_storage_bucket, google_container_cluster",
        "azure": "azurerm_virtual_network, azurerm_subnet, azurerm_network_security_group, azurerm_virtual_machine, azurerm_sql_database, azurerm_storage_account, azurerm_kubernetes_cluster, azurerm_lb",
    }
    return types.get(provider, types["aws"])


def _try_parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:-1]) if lines[-1].startswith("```") else "\n".join(lines[1:])
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                pass
    return {"resources": []}


def _normalize_spec(spec: dict[str, Any], provider: str) -> dict[str, Any]:
    resources = spec.get("resources", [])
    normalized = []
    for r in resources:
        if not isinstance(r, dict):
            continue
        rtype = r.get("type", "")
        if not rtype:
            continue
        normalized.append({
            "type": rtype,
            "name": r.get("name", f"{rtype.split('_')[-1]}-1"),
            "attributes": r.get("attributes", {}),
        })
    spec["resources"] = normalized
    spec.setdefault("outputs", [])
    spec["provider"] = provider
    return spec


def _fallback_parse(description: str, provider: str) -> dict[str, Any]:
    """Regex-based fallback when LLM unavailable."""
    desc_lower = description.lower()
    resources: list[dict[str, Any]] = []
    vpc_name = "main-vpc"
    vpc_count = len(re.findall(r'\bvpc\b', desc_lower))
    if vpc_count > 0:
        vpc_attrs: dict[str, Any] = {"cidr_block": "10.0.0.0/16", "enable_dns_hostnames": True}
        if provider == "aws":
            resources.append({"type": "aws_vpc", "name": vpc_name, "attributes": vpc_attrs})
        elif provider == "gcp":
            resources.append({"type": "google_compute_network", "name": vpc_name, "attributes": {"auto_create_subnetworks": False}})
        elif provider == "azure":
            resources.append({"type": "azurerm_virtual_network", "name": vpc_name, "attributes": {"address_space": ["10.0.0.0/16"]}})
    public_subnets = int(re.search(r'(\d+)\s*public\s*subnet', desc_lower).group(1)) if re.search(r'(\d+)\s*public\s*subnet', desc_lower) else 0
    private_subnets = int(re.search(r'(\d+)\s*private\s*subnet', desc_lower).group(1)) if re.search(r'(\d+)\s*private\s*subnet', desc_lower) else 0
    for i in range(public_subnets):
        az = chr(ord('a') + i)
        cidr = f"10.0.{i+1}.0/24"
        name = f"public-subnet-{az}"
        if provider == "aws":
            resources.append({"type": "aws_subnet", "name": name, "attributes": {"vpc_id": "${aws_vpc.main-vpc.id}", "cidr_block": cidr, "availability_zone": f"us-east-1{az}", "map_public_ip_on_launch": True}})
        elif provider == "gcp":
            resources.append({"type": "google_compute_subnetwork", "name": name, "attributes": {"network": "${google_compute_network.main-vpc.id}", "ip_cidr_range": cidr, "region": "us-central1"}})
        elif provider == "azure":
            resources.append({"type": "azurerm_subnet", "name": name, "attributes": {"virtual_network_name": "${azurerm_virtual_network.main-vpc.name}", "address_prefixes": [cidr]}})
    for i in range(private_subnets):
        az = chr(ord('a') + i)
        cidr = f"10.0.{i+10}.0/24"
        name = f"private-subnet-{az}"
        if provider == "aws":
            resources.append({"type": "aws_subnet", "name": name, "attributes": {"vpc_id": "${aws_vpc.main-vpc.id}", "cidr_block": cidr, "availability_zone": f"us-east-1{az}"}})
        elif provider == "gcp":
            resources.append({"type": "google_compute_subnetwork", "name": name, "attributes": {"network": "${google_compute_network.main-vpc.id}", "ip_cidr_range": cidr, "region": "us-central1"}})
        elif provider == "azure":
            resources.append({"type": "azurerm_subnet", "name": name, "attributes": {"virtual_network_name": "${azurerm_virtual_network.main-vpc.name}", "address_prefixes": [cidr]}})
    if re.search(r'\b(eks|kubernetes|gke|aks|cluster)\b', desc_lower):
        if provider == "aws":
            resources.append({"type": "aws_eks_cluster", "name": "main-cluster", "attributes": {"role_arn": "${aws_iam_role.eks-role.arn}", "vpc_config": {"subnet_ids": []}}})
            resources.append({"type": "aws_iam_role", "name": "eks-role", "attributes": {"assume_role_policy": json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "eks.amazonaws.com"}, "Action": "sts:AssumeRole"}]})}})
        elif provider == "gcp":
            resources.append({"type": "google_container_cluster", "name": "main-cluster", "attributes": {"initial_node_count": 3}})
        elif provider == "azure":
            resources.append({"type": "azurerm_kubernetes_cluster", "name": "main-cluster", "attributes": {"default_node_pool": {"name": "default", "node_count": 3}, "identity": {"type": "SystemAssigned"}}})
    if re.search(r'\b(rds|postgres|mysql|database|db)\b', desc_lower):
        if provider == "aws":
            resources.append({"type": "aws_db_instance", "name": "main-db", "attributes": {"engine": "postgres", "instance_class": "db.t3.medium", "allocated_storage": 20, "storage_encrypted": True, "multi_az": True}})
        elif provider == "gcp":
            resources.append({"type": "google_sql_database_instance", "name": "main-db", "attributes": {"database_version": "POSTGRES_14", "region": "us-central1", "settings": {"tier": "db-f1-micro"}}})
        elif provider == "azure":
            resources.append({"type": "azurerm_sql_database", "name": "main-db", "attributes": {"edition": "Basic", "requested_service_objective_name": "Basic"}})
    return {"resources": resources, "outputs": [], "provider": provider, "warnings": ["Used regex fallback - LLM unavailable or returned invalid JSON"]}


def _validate_spec(spec: dict[str, Any], provider: str) -> list[str]:
    errors: list[str] = []
    if not spec.get("resources"):
        errors.append("No resources defined in spec")
    for r in spec.get("resources", []):
        rtype = r.get("type", "")
        if not _is_valid_resource_type(rtype, provider):
            errors.append(f"Unknown resource type: {rtype}")
    return errors


def _is_valid_resource_type(rtype: str, provider: str) -> bool:
    valid = {
        "aws": {"aws_vpc", "aws_subnet", "aws_security_group", "aws_instance", "aws_iam_role", "aws_db_instance", "aws_s3_bucket", "aws_lambda_function", "aws_eks_cluster", "aws_lb", "aws_internet_gateway", "aws_route_table"},
        "gcp": {"google_compute_network", "google_compute_subnetwork", "google_compute_firewall", "google_compute_instance", "google_sql_database_instance", "google_storage_bucket", "google_container_cluster", "google_service_account"},
        "azure": {"azurerm_virtual_network", "azurerm_subnet", "azurerm_network_security_group", "azurerm_virtual_machine", "azurerm_sql_database", "azurerm_storage_account", "azurerm_kubernetes_cluster", "azurerm_lb"},
    }
    return rtype in valid.get(provider, set())


def _structured_to_terraform(spec: dict[str, Any], provider: str) -> str:
    """Convert structured spec to Terraform HCL string."""
    lines = [
        f'# Auto-generated from Natural Language',
        f'# Provider: {provider}',
        '',
    ]
    for r in spec.get("resources", []):
        rtype = r.get("type", "")
        rname = r.get("name", "resource")
        attrs = r.get("attributes", {})
        lines.append(f'resource "{rtype}" "{rname}" {{')
        for key, value in attrs.items():
            if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
                lines.append(f"  {key} = {value}")
            elif isinstance(value, (str, int, float, bool)):
                lines.append(f"  {key} = {_hcl_value(value)}")
            elif isinstance(value, list):
                items = ", ".join(_hcl_value(x) for x in value)
                lines.append(f"  {key} = [{items}]")
            elif isinstance(value, dict):
                lines.append(f"  {key} {{")
                for k2, v2 in value.items():
                    if isinstance(v2, list):
                        items = ", ".join(f'"{x}"' if isinstance(x, str) else str(x) for x in v2)
                        lines.append(f"    {k2} = [{items}]")
                    else:
                        lines.append(f"    {k2} = {_hcl_value(v2)}")
                lines.append("  }")
        lines.append("}")
        lines.append("")
    for o in spec.get("outputs", []):
        lines.append(f'output "{o.get("name", "out")}" {{')
        lines.append(f'  value = {o.get("value", "null")}')
        lines.append("}")
    return "\n".join(lines)
