"""OPA policy service - evaluation, versioning, authoring."""
from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from datetime import datetime 
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db import ComplianceFinding, ComplianceScan, ComplianceStatus, Policy

logger = logging.getLogger(__name__)

def _rego_data_path(rego_content: str) -> str:
    """Derive the OPA REST `data` path from a policy's `package` declaration."""
    match = re.search(r"^\s*package\s+([\w.]+)", rego_content, re.MULTILINE)
    if match:
        return match.group(1).replace(".", "/")
    return "iac/violation"


async def evaluate_policies(
    db: AsyncSession,
    scan_id: UUID,
    resources: list[dict],
    policy_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate OPA policies against resources. Returns list of findings."""
    findings: list[dict[str, Any]] = []
    query = select(Policy).where(Policy.enabled == True)
    if policy_names:
        query = query.where(Policy.name.in_(policy_names))
    policies = (await db.execute(query)).scalars().all()

    all_violations = []  # NEW: collect for webhook

    for policy in policies:
        try:
            violations = await _evaluate_single_policy(policy, resources)
            for v in violations:
                finding = ComplianceFinding(
                    scan_id=scan_id,
                    control_id=f"OPA-{policy.name}",
                    control_title=policy.description or policy.name,
                    severity=policy.severity,
                    status=ComplianceStatus.FAIL,
                    evidence={"message": v, "policy_id": str(policy.id)},
                    remediation_guidance=f"Review OPA policy: {policy.name}",
                )
                db.add(finding)
                findings.append({"policy": policy.name, "message": v, "severity": policy.severity})

                # NEW: collect for webhook
                all_violations.append({
                    "policy": policy.name,
                    "message": v,
                    "severity": policy.severity,
                    "resource_id": "unknown",
                    "timestamp": datetime.utcnow().isoformat(),
                })
        except Exception as e:
            logger.error(f"OPA policy {policy.name} failed: {e}")

    await db.commit()

    # NEW: fire-and-forget webhook
    if all_violations and settings.policy_webhook_url:
        try:
            await _send_policy_webhook(all_violations)
        except Exception as e:
            logger.warning(f"Policy webhook failed: {e}")

    return findings


# =============================================================
# Webhook Helper (NEW)
# =============================================================

async def _send_policy_webhook(violations: list[dict]) -> None:
    """Send policy violations to configured webhook URL."""
    if not settings.policy_webhook_url:
        return
    try:
        async with httpx.AsyncClient(timeout=settings.policy_webhook_timeout) as client:
            await client.post(
                settings.policy_webhook_url,
                json={
                    "event": "policy_violations",
                    "count": len(violations),
                    "violations": violations[:100],  # Cap at 100
                },
            )
    except Exception as e:
        logger.warning(f"Webhook POST to {settings.policy_webhook_url} failed: {e}")



async def test_policy_locally(rego_content: str, input_data: dict) -> dict[str, Any]:
    """Test a Rego policy locally with opa eval."""
    data_path = _rego_data_path(rego_content)
    query = f"data.{data_path.replace('/', '.')}.deny"
    policy_file = Path("/tmp/policy_test.rego")
    try:
        policy_file.write_text(rego_content)
        process = subprocess.run(
            ["opa", "eval", query, "--data", str(policy_file), "--stdin-input", "--format=json"],
            input=json.dumps(input_data),
            capture_output=True,
            text=True,
            timeout=10,
        )
        if process.returncode == 0:
            try:
                result = json.loads(process.stdout)
                violations = []
                for r in result.get("result", []):
                    expr = r.get("expressions", [])
                    for e in expr:
                        v = e.get("value", [])
                        if isinstance(v, list):
                            violations.extend(v)
                        elif isinstance(v, str):
                            violations.append(v)
                return {"violations": violations, "valid": True, "errors": []}
            except json.JSONDecodeError:
                return {"violations": [], "valid": True, "errors": ["Could not parse OPA output"]}
        return {"violations": [], "valid": False, "errors": [process.stderr[:500]]}
    except FileNotFoundError:
        return await _test_policy_via_http(rego_content, input_data)
    except subprocess.TimeoutExpired:
        return {"violations": [], "valid": False, "errors": ["OPA eval timed out"]}
    except Exception as e:
        return {"violations": [], "valid": False, "errors": [str(e)[:500]]}
    finally:
        policy_file.unlink(missing_ok=True)


async def _test_policy_via_http(rego_content: str, input_data: dict) -> dict[str, Any]:
    data_path = _rego_data_path(rego_content)
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                f"{settings.opa_url}/v1/compile",
                json={"query": f"data.{data_path.replace('/', '.')}", "input": input_data, "unknowns": ["input.resources"]},
            )
            if response.status_code == 200:
                result = response.json().get("result", {})
                violations = []
                for v in (result.get("violation") or []):
                    if isinstance(v, str):
                        violations.append(v)
                return {"violations": violations, "valid": True, "errors": []}
            return {"violations": [], "valid": False, "errors": [f"HTTP {response.status_code}"]}
    except Exception as e:
        return {"violations": [], "valid": False, "errors": [str(e)[:200]]}


async def _evaluate_single_policy(policy: Policy, resources: list[dict]) -> list[str]:
    input_data = {"resources": resources}
    data_path = _rego_data_path(policy.rego_content)
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                f"{settings.opa_url}/v1/data/{data_path}",
                json={"input": input_data},
            )
            if response.status_code == 200:
                result = response.json().get("result", {})
                violations = []
                for v in (result.get("deny") or []):
                    if isinstance(v, str):
                        violations.append(v)
                return violations
    except Exception:
        pass
    return await _eval_via_subprocess(policy.rego_content, input_data)


async def _eval_via_subprocess(rego_content: str, input_data: dict) -> list[str]:
    data_path = _rego_data_path(rego_content).replace("/", ".")
    try:
        policy_path = Path("/tmp/eval_policy.rego")
        policy_path.write_text(rego_content)
        process = subprocess.run(
            ["opa", "eval", "-d", str(policy_path), "-i", "/dev/stdin", "--format=json", f"data.{data_path}.deny"],
            input=json.dumps(input_data),
            capture_output=True,
            text=True,
            timeout=10,
        )
        if process.returncode == 0:
            result = json.loads(process.stdout)
            violations = []
            for r in result.get("result", []):
                exprs = r.get("expressions", [])
                for e in exprs:
                    v = e.get("value", [])
                    if isinstance(v, list):
                        violations.extend([x for x in v if isinstance(x, str)])
            return violations
    except Exception:
        pass
    return []


def save_policy_to_disk(name: str, rego_content: str) -> Path:
    """Save a Rego policy to the watched policies directory (live OPA reload)."""
    policy_path = Path(settings.opa_policy_path) / f"{name}.rego"
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    policy_path.write_text(rego_content)
    return policy_path


def delete_policy_from_disk(name: str) -> bool:
    policy_path = Path(settings.opa_policy_path) / f"{name}.rego"
    if policy_path.exists():
        policy_path.unlink()
        return True
    return False
