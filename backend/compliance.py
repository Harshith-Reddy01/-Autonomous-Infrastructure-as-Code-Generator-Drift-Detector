"""CIS compliance + OPA evaluation.
Point 1: Expanded CIS control library (200+ controls via cis_controls_full.json)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db import (
    CloudAccount, CloudProvider, ComplianceFinding, ComplianceScan,
    ComplianceStatus, Policy, ScanStatus,
)
from services.policy_service import evaluate_policies

logger = logging.getLogger(__name__)


# =============================================================
# CIS Control Library Loader (Point 1 - NEW)
# =============================================================

_CIS_CONTROLS_PATH = Path(settings.compliance_rules_path)
_cis_controls_cache: dict[str, list[dict]] = {}


def _load_cis_controls() -> dict[str, list[dict]]:
    """Load and cache the full CIS control library from cis_controls_full.json."""
    global _cis_controls_cache
    if _cis_controls_cache:
        return _cis_controls_cache
    try:
        if _CIS_CONTROLS_PATH.exists():
            with open(_CIS_CONTROLS_PATH) as f:
                data = json.load(f)
                _cis_controls_cache = data.get("controls", {})
                logger.info(f"Loaded {sum(len(v) for v in _cis_controls_cache.values())} CIS controls from library")
                return _cis_controls_cache
    except Exception as e:
        logger.warning(f"Failed to load CIS controls: {e}")
    return {}


def _evaluate_predicate(resource_attrs: dict, predicate: dict) -> bool:
    """Evaluate a CIS control predicate against resource attributes.

    Predicate examples:
        {"type": "aws_s3_bucket", "all_users": true}
        {"type": "azurerm_storage_account", "https_only": false}
        {"type": "aws_security_group", "ingress_cidr": "0.0.0.0/0"}
    """
    if not predicate:
        return False

    # Type match
    if "type" in predicate:
        if resource_attrs.get("_type") != predicate["type"]:
            return False

    # Direct attribute match
    for key, expected in predicate.items():
        if key in ("type",):
            continue
        actual = resource_attrs.get(key)
        if isinstance(expected, bool):
            if bool(actual) != expected:
                return False
        elif isinstance(expected, str) and expected.endswith(","):
            allowed = [v.strip() for v in expected.split(",")]
            if actual not in allowed:
                return False
        elif actual != expected:
            return False

    return True


def _generate_findings_from_cis_library(provider: str, resources: list[dict]) -> list[dict[str, Any]]:
    """Generate compliance findings by iterating the CIS control library.

    For each control in the library:
    - If control has a predicate: check all resources of matching type, mark FAIL if any match
    - If no predicate: mark as MANUAL (requires human review)
    """
    controls = _load_cis_controls()
    provider_controls = controls.get(provider, [])
    findings = []

    # Index resources by type for efficient lookup
    resources_by_type: dict[str, list[dict]] = {}
    for r in resources:
        rtype = r.get("type", "other")
        r["_type"] = rtype  # Tag for predicate evaluation
        resources_by_type.setdefault(rtype, []).append(r)

    for control in provider_controls:
        predicate = control.get("predicate")
        if not predicate:
            # Manual review or external check (no predicate defined)
            findings.append({
                "control_id": control["id"],
                "title": control["title"],
                "severity": control.get("severity", "medium"),
                "status": ComplianceStatus.MANUAL,
                "evidence": {"note": "Manual review required"},
                "remediation": control.get("remediation", "Review this control manually"),
            })
            continue

        # Check resources against predicate
        target_type = predicate.get("type")
        matching_resources = resources_by_type.get(target_type, [])

        violations = [r for r in matching_resources if _evaluate_predicate(r, predicate)]

        if violations:
            findings.append({
                "control_id": control["id"],
                "title": control["title"],
                "severity": control.get("severity", "medium"),
                "status": ComplianceStatus.FAIL,
                "evidence": {
                    "violations": [
                        r.get("name", r.get("id", "unknown")) for r in violations[:10]
                    ],
                    "violation_count": len(violations),
                },
                "remediation": control.get("remediation", "Review and remediate"),
            })
        else:
            findings.append({
                "control_id": control["id"],
                "title": control["title"],
                "severity": control.get("severity", "medium"),
                "status": ComplianceStatus.PASS,
                "evidence": {
                    "note": f"No violations found in {len(matching_resources)} resources",
                    "resources_checked": len(matching_resources),
                },
                "remediation": None,
            })

    return findings


# =============================================================
# Replacement fallback functions (Point 1 - REPLACED)
# Now call the library loader with passed resources
# =============================================================

def _fallback_aws_findings(resources: list[dict] | None = None) -> list[dict[str, Any]]:
    """Generate AWS compliance findings from CIS control library (200+ controls)."""
    return _generate_findings_from_cis_library("aws", resources or [])


def _fallback_gcp_findings(resources: list[dict] | None = None) -> list[dict[str, Any]]:
    """Generate GCP compliance findings from CIS control library."""
    return _generate_findings_from_cis_library("gcp", resources or [])


def _fallback_azure_findings(resources: list[dict] | None = None) -> list[dict[str, Any]]:
    """Generate Azure compliance findings from CIS control library."""
    return _generate_findings_from_cis_library("azure", resources or [])


# =============================================================
# Main Compliance Evaluation
# =============================================================

async def evaluate_compliance(db: AsyncSession, scan: ComplianceScan) -> float:
    """Run CIS + OPA compliance scan. Returns score 0-100.

    Uses Prowler when available, falls back to CIS control library.
    """
    account = (await db.execute(
        select(CloudAccount).where(CloudAccount.id == scan.cloud_account_id)
    )).scalar_one_or_none()

    if not account:
        scan.status = ScanStatus.FAILED
        await db.commit()
        return 0.0

    findings: list[dict[str, Any]] = []

    # Run Prowler (or fallback to CIS library) per provider
    if scan.provider == CloudProvider.AWS:
        findings.extend(await _run_prowler_aws(account, scan))
    elif scan.provider == CloudProvider.GCP:
        findings.extend(await _run_prowler_gcp(account, scan))
    elif scan.provider == CloudProvider.AZURE:
        findings.extend(await _run_prowler_azure(account, scan))

    # Run OPA custom policies
    resources = await _get_resources_as_dicts(db, account.id)
    opa_findings = await evaluate_policies(db, scan.id, resources)
    for f in opa_findings:
        findings.append({
            "control_id": f"OPA-{f['policy']}",
            "title": f["policy"],
            "severity": f["severity"],
            "status": ComplianceStatus.FAIL,
            "evidence": {"message": f["message"]},
            "remediation": f"Review OPA policy: {f['policy']}",
        })

    # Calculate score
    pass_count = sum(1 for f in findings if f["status"] == ComplianceStatus.PASS)
    fail_count = sum(1 for f in findings if f["status"] == ComplianceStatus.FAIL)
    manual_count = sum(1 for f in findings if f["status"] == ComplianceStatus.MANUAL)
    total_scored = pass_count + fail_count
    score = (pass_count / total_scored * 100.0) if total_scored > 0 else 0.0

    # Update scan record
    scan.pass_count = pass_count
    scan.fail_count = fail_count
    scan.manual_count = manual_count
    scan.score = score
    try:
        from main import COMPLIANCE_SCORE
        COMPLIANCE_SCORE.set(score)
    except Exception:
        pass  # Gauge may not be available in tests

    # Persist findings
    for f in findings:
        finding = ComplianceFinding(
            scan_id=scan.id,
            control_id=f["control_id"],
            control_title=f["title"],
            severity=f["severity"],
            status=f["status"],
            evidence=f.get("evidence", {}),
            remediation_guidance=f.get("remediation"),
        )
        db.add(finding)

    await db.commit()
    logger.info(
        f"Compliance scan {scan.id} ({scan.provider.value}): "
        f"score={score:.1f}%, pass={pass_count}, fail={fail_count}, manual={manual_count}"
    )
    return score


async def get_compliance_summary(db: AsyncSession) -> dict[str, Any]:
    """Aggregate compliance summary across recent scans."""
    scans = (await db.execute(
        select(ComplianceScan).order_by(ComplianceScan.created_at.desc()).limit(20)
    )).scalars().all()

    if not scans:
        return {
            "overall_score": 0.0,
            "by_provider": {},
            "by_framework": {},
            "trend": [],
            "critical_findings": [],
        }

    overall = sum(s.score for s in scans) / len(scans)

    by_provider: dict[str, list] = {}
    for s in scans:
        prov = s.provider.value if hasattr(s.provider, 'value') else str(s.provider)
        by_provider.setdefault(prov, []).append(s.score)
    by_provider_avg = {k: sum(v) / len(v) for k, v in by_provider.items()}

    # Critical findings
    crit_q = (
        select(ComplianceFinding)
        .where(
            ComplianceFinding.severity == "CRITICAL",
            ComplianceFinding.status == ComplianceStatus.FAIL,
        )
        .limit(10)
    )
    critical = (await db.execute(crit_q)).scalars().all()

    return {
        "overall_score": overall,
        "by_provider": by_provider_avg,
        "by_framework": {s.framework: s.score for s in scans},
        "trend": [{"date": s.created_at.isoformat(), "score": s.score} for s in scans],
        "critical_findings": [_finding_to_dict(f) for f in critical],
    }


def _finding_to_dict(f: ComplianceFinding) -> dict:
    """Convert ComplianceFinding ORM to dict."""
    return {
        "id": str(f.id),
        "control_id": f.control_id,
        "control_title": f.control_title,
        "severity": f.severity,
        "status": f.status.value if hasattr(f.status, 'value') else str(f.status),
        "evidence": f.evidence,
        "remediation_guidance": f.remediation_guidance,
        "created_at": f.created_at.isoformat(),
    }


# =============================================================
# Resource Helpers
# =============================================================

async def _get_resources_as_dicts(db: AsyncSession, account_id: UUID) -> list[dict]:
    """Get resources for an account as dicts suitable for OPA/CIS evaluation."""
    from db import Resource
    q = select(Resource).where(Resource.cloud_account_id == account_id).limit(500)
    resources = (await db.execute(q)).scalars().all()
    return [
        {
            "type": r.resource_type.value if hasattr(r.resource_type, 'value') else str(r.resource_type),
            "name": r.name,
            "attributes": r.attributes or {},
            "tags": r.tags or {},
        }
        for r in resources
    ]


# =============================================================
# Prowler Integration (with CIS Library Fallback)
# =============================================================

async def _run_prowler_aws(account: CloudAccount, scan: ComplianceScan) -> list[dict[str, Any]]:
    """Run Prowler for AWS CIS benchmark. Falls back to CIS library if Prowler unavailable."""
    output_dir = f"/tmp/prowler/{scan.id}"
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    output_file = f"{output_dir}/prowler-output.json"

    cmd = [
        settings.prowler_bin,
        "--provider", "aws",
        "--output-formats", "json",
        "--output-filename", output_file,
        "--quiet",
    ]
    if account.role_arn:
        cmd += ["--role", account.role_arn]
        if account.external_id:
            cmd += ["--external-id", account.external_id]
    endpoint = os.getenv("AWS_ENDPOINT_URL")
    if endpoint:
        cmd += ["--endpoint", endpoint]

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await asyncio.wait_for(process.communicate(), timeout=1800)
    except (asyncio.TimeoutError, FileNotFoundError) as e:
        logger.warning(f"Prowler execution failed: {e}, using CIS library fallback")
        resources = await _get_resources_as_dicts(db, account.id)  # MODIFIED: pass resources
        return _fallback_aws_findings(resources)

    if not Path(output_file).exists():
        logger.warning("Prowler output not found, using CIS library fallback")
        resources = await _get_resources_as_dicts(db, account.id)  # MODIFIED: pass resources
        return _fallback_aws_findings(resources)

    try:
        with open(output_file) as f:
            prowler_data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"Failed to parse Prowler output: {e}, using fallback")
        resources = await _get_resources_as_dicts(db, account.id)  # MODIFIED: pass resources
        return _fallback_aws_findings(resources)

    # Parse Prowler output
    findings = []
    for check in prowler_data:
        status = {
            "PASS": ComplianceStatus.PASS,
            "FAIL": ComplianceStatus.FAIL,
            "INFO": ComplianceStatus.MANUAL,
        }.get(check.get("Status", "INFO"), ComplianceStatus.MANUAL)

        findings.append({
            "control_id": check.get("CheckID", "unknown"),
            "title": check.get("CheckTitle", ""),
            "severity": check.get("Severity", "medium").lower(),
            "status": status,
            "evidence": {
                "resource": check.get("ResourceId", ""),
                "region": check.get("Region", ""),
                "raw": check,
            },
            "remediation": check.get("Remediation", {}).get("Recommendation", {}).get("Text", ""),
        })

    return findings


async def _run_prowler_gcp(account: CloudAccount, scan: ComplianceScan) -> list[dict[str, Any]]:
    """Run Prowler for GCP CIS benchmark. Falls back to CIS library."""
    # Try Prowler first
    output_dir = f"/tmp/prowler/{scan.id}"
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    output_file = f"{output_dir}/gcp-output.json"

    cmd = [
        settings.prowler_bin,
        "--provider", "gcp",
        "--project", account.account_id,
        "--output-formats", "json",
        "--output-filename", output_file,
    ]

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await asyncio.wait_for(process.communicate(), timeout=1800)

        if Path(output_file).exists():
            with open(output_file) as f:
                prowler_data = json.load(f)
            # Parse similar to AWS
            findings = []
            for check in prowler_data:
                status = {
                    "PASS": ComplianceStatus.PASS,
                    "FAIL": ComplianceStatus.FAIL,
                    "INFO": ComplianceStatus.MANUAL,
                }.get(check.get("Status", "INFO"), ComplianceStatus.MANUAL)
                findings.append({
                    "control_id": check.get("CheckID", "unknown"),
                    "title": check.get("CheckTitle", ""),
                    "severity": check.get("Severity", "medium").lower(),
                    "status": status,
                    "evidence": {"resource": check.get("ResourceId", ""), "raw": check},
                    "remediation": check.get("Remediation", {}).get("Recommendation", {}).get("Text", ""),
                })
            return findings
    except (asyncio.TimeoutError, FileNotFoundError, json.JSONDecodeError, OSError) as e:
        logger.warning(f"Prowler GCP failed: {e}, using CIS library fallback")

    # Fallback to CIS control library
    resources = await _get_resources_as_dicts(db, account.id)
    return _fallback_gcp_findings(resources)


async def _run_prowler_azure(account: CloudAccount, scan: ComplianceScan) -> list[dict[str, Any]]:
    """Run Prowler for Azure CIS benchmark. Falls back to CIS library."""
    output_dir = f"/tmp/prowler/{scan.id}"
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    output_file = f"{output_dir}/azure-output.json"

    cmd = [
        settings.prowler_bin,
        "--provider", "azure",
        "--az-identity-auth-method", "env",
        "--subscription-id", account.account_id,
        "--output-formats", "json",
        "--output-filename", output_file,
    ]

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await asyncio.wait_for(process.communicate(), timeout=1800)

        if Path(output_file).exists():
            with open(output_file) as f:
                prowler_data = json.load(f)
            findings = []
            for check in prowler_data:
                status = {
                    "PASS": ComplianceStatus.PASS,
                    "FAIL": ComplianceStatus.FAIL,
                    "INFO": ComplianceStatus.MANUAL,
                }.get(check.get("Status", "INFO"), ComplianceStatus.MANUAL)
                findings.append({
                    "control_id": check.get("CheckID", "unknown"),
                    "title": check.get("CheckTitle", ""),
                    "severity": check.get("Severity", "medium").lower(),
                    "status": status,
                    "evidence": {"resource": check.get("ResourceId", ""), "raw": check},
                    "remediation": check.get("Remediation", {}).get("Recommendation", {}).get("Text", ""),
                })
            return findings
    except (asyncio.TimeoutError, FileNotFoundError, json.JSONDecodeError, OSError) as e:
        logger.warning(f"Prowler Azure failed: {e}, using CIS library fallback")

    # Fallback to CIS control library
    resources = await _get_resources_as_dicts(db, account.id)
    return _fallback_azure_findings(resources)
