"""Drift detection - semantic + cascading + incremental."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import boto3
from botocore.exceptions import ClientError
from deepdiff import DeepDiff
from netaddr import IPNetwork
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db import (
    CloudAccount, CloudProvider, DriftEvent, DriftSeverity,
    Resource, ResourceType, Scan, StateSnapshot,
)
from providers import ProviderRegistry

logger = logging.getLogger(__name__)


async def compare_state_live(db: AsyncSession, incremental: bool = False) -> list[DriftEvent]:
    """Compare declared state with live state, return drift events."""
    if incremental and settings.drift_incremental:
        changed_accounts = await _get_changed_accounts(db)
        logger.info(f"Incremental mode: {len(changed_accounts)} accounts with changes")
    else:
        changed_accounts = None
    events: list[DriftEvent] = []
    account_query = select(CloudAccount).where(CloudAccount.is_active == True)
    accounts = (await db.execute(account_query)).scalars().all()
    for account in accounts:
        if changed_accounts is not None and account.account_id not in changed_accounts:
            continue
        try:
            account_events = await _compare_account(db, account)
            events.extend(account_events)
        except Exception as e:
            logger.exception(f"Drift check failed for {account.account_id}: {e}")
    for e in events:
        db.add(e)
    await db.commit()
    return events


async def get_drift_summary(db: AsyncSession) -> dict[str, Any]:
    cutoff = datetime.utcnow() - timedelta(days=30)
    sev_q = select(DriftEvent.severity, func.count(DriftEvent.id)).where(DriftEvent.detected_at > cutoff).group_by(DriftEvent.severity)
    by_severity = {
    (row[0].value if hasattr(row[0], "value") else str(row[0])): row[1]
    for row in (await db.execute(sev_q)).all()
    }
    prov_q = (
        select(Resource.provider, func.count(DriftEvent.id))
        .join(DriftEvent, DriftEvent.resource_id == Resource.id)
        .where(DriftEvent.detected_at > cutoff)
        .group_by(Resource.provider)
    )
    by_provider = {row[0]: row[1] for row in (await db.execute(prov_q)).all()}
    recent_q = select(DriftEvent).order_by(DriftEvent.detected_at.desc()).limit(20)
    recent = (await db.execute(recent_q)).scalars().all()
    return {
        "total_events": sum(by_severity.values()),
        "by_severity": by_severity,
        "by_provider": by_provider,
        "recent_events": [
            {
                "id": str(e.id), "resource_id": str(e.resource_id), "scan_id": str(e.scan_id),
                "severity": e.severity.value if hasattr(e.severity, 'value') else str(e.severity),
                "attribute_name": e.attribute_name, "declared_value": e.declared_value,
                "actual_value": e.actual_value, "semantic_equivalent": e.semantic_equivalent,
                "cascade_affected": e.cascade_affected, "root_cause": e.root_cause,
                "detected_at": e.detected_at.isoformat(), "remediated": e.remediated,
            }
            for e in recent
        ],
    }


async def _get_changed_accounts(db: AsyncSession) -> set[str]:
    """Get set of account_ids with recent changes via CloudTrail/audit logs.
    
    Supports AWS (CloudTrail), GCP (Cloud Audit Logs), Azure (Activity Log).
    """
    changed: set[str] = set()
    cutoff = datetime.utcnow() - timedelta(hours=1)
    query = select(CloudAccount).where(CloudAccount.is_active == True)
    accounts = (await db.execute(query)).scalars().all()
    
    for account in accounts:
        try:
            if account.provider == CloudProvider.AWS:
                if _aws_has_recent_changes(account, cutoff):
                    changed.add(account.account_id)
            elif account.provider == CloudProvider.GCP:
                if _gcp_has_recent_changes(account, cutoff):  # NEW
                    changed.add(account.account_id)
            elif account.provider == CloudProvider.AZURE:
                if _azure_has_recent_changes(account, cutoff):  # NEW
                    changed.add(account.account_id)
        except Exception as e:
            logger.warning(f"Change detection failed for {account.account_id}: {e}")
            changed.add(account.account_id)  # Fall back to full scan
    return changed



def _aws_has_recent_changes(account: CloudAccount, cutoff: datetime) -> bool:
    try:
        cloudtrail = boto3.client("cloudtrail", region_name=account.regions[0] if account.regions else "us-east-1")
        response = cloudtrail.lookup_events(
            LookupAttributes=[{"AttributeKey": "EventSource", "AttributeValue": "ec2.amazonaws.com"}],
            StartTime=cutoff,
            MaxItems=10,
        )
        return len(response.get("Events", [])) > 0
    except ClientError:
        return True
    
# =============================================================
# GCP & Azure Change Detection (NEW)
# =============================================================

def _gcp_has_recent_changes(account: CloudAccount, cutoff: datetime) -> bool:
    """Check GCP Cloud Audit Logs for recent changes in this project.
    
    Returns True if any audit log entries exist since cutoff.
    Falls back to True (assume changed) if credentials/logging unavailable.
    """
    try:
        from google.cloud import logging_v2
        from datetime import timezone
        client = logging_v2.Client(project=account.account_id)
        cutoff_utc = cutoff.replace(tzinfo=timezone.utc) if cutoff.tzinfo is None else cutoff
        entries = client.list_entries(
            filter_=f'severity>=WARNING AND timestamp>="{cutoff_utc.isoformat()}"',
            page_size=50,
        )
        return any(True for _ in entries)
    except Exception as e:
        logger.debug(f"GCP audit log query failed for {account.account_id}: {e}")
        return True  # Conservative: assume changed if we can't check


def _azure_has_recent_changes(account: CloudAccount, cutoff: datetime) -> bool:
    """Check Azure Activity Log for recent changes in this subscription.
    
    Returns True if any activity log entries exist since cutoff.
    Falls back to True (assume changed) if credentials/monitor unavailable.
    """
    try:
        from azure.mgmt.monitor import MonitorManagementClient
        from azure.identity import DefaultAzureCredential
        from datetime import timezone

        cred = DefaultAzureCredential()
        client = MonitorManagementClient(
            credential=cred,
            subscription_id=account.account_id,
        )
        cutoff_utc = cutoff.replace(tzinfo=timezone.utc) if cutoff.tzinfo is None else cutoff
        activities = client.activity_logs.list(
            filter=f"eventTimestamp ge '{cutoff_utc.isoformat()}'",
        )
        return any(True for _ in activities)
    except Exception as e:
        logger.debug(f"Azure activity log query failed for {account.account_id}: {e}")
        return True  # Conservative: assume changed if we can't check



async def _compare_account(db: AsyncSession, account: CloudAccount) -> list[DriftEvent]:
    snap_q = (
        select(StateSnapshot)
        .where(StateSnapshot.cloud_account_id == account.id, StateSnapshot.valid_to.is_(None))
        .order_by(StateSnapshot.valid_from.desc())
        .limit(1)
    )
    snapshot = (await db.execute(snap_q)).scalar_one_or_none()
    if not snapshot:
        return []
    res_q = select(Resource).where(Resource.cloud_account_id == account.id)
    resources = (await db.execute(res_q)).scalars().all()
    try:
        provider = ProviderRegistry.get(account.provider)
    except ValueError:
        return []
    live_resources: dict[str, dict] = {}
    for region in account.regions or ["us-east-1"]:
        try:
            live = await provider.list_resources(account.account_id, region)
            for r in live:
                live_resources[r["external_id"]] = r
        except Exception as e:
            logger.warning(f"Live scan failed for {account.account_id}/{region}: {e}")
    events: list[DriftEvent] = []
    declared = {r.external_id: r for r in resources}
    for ext_id, resource in declared.items():
        if ext_id not in live_resources:
            scan_id = resource.scan_id
            events.append(DriftEvent(
                resource_id=resource.id, scan_id=scan_id,
                severity=DriftSeverity.FUNCTIONAL, attribute_name="existence",
                declared_value={"present": True}, actual_value={"present": False},
                semantic_equivalent=False, cascade_affected=[],
                root_cause="resource_missing_in_cloud",
            ))
            continue
        live_attrs = live_resources[ext_id].get("attributes", {})
        declared_attrs = resource.attributes
        events.extend(_compare_attributes(resource, declared_attrs, live_attrs))
    scan_q = select(Scan).where(Scan.cloud_account_id == account.id, Scan.status == "completed").order_by(Scan.created_at.desc()).limit(1)
    latest_scan = (await db.execute(scan_q)).scalar_one_or_none()
    if latest_scan:
        for ext_id, live in live_resources.items():
            if ext_id not in declared:
                events.append(DriftEvent(
                    scan_id=latest_scan.id, severity=DriftSeverity.FUNCTIONAL,
                    attribute_name="undeclared_resource", declared_value=None,
                    actual_value={"name": live.get("name"), "type": live.get("type")},
                    semantic_equivalent=False, cascade_affected=[],
                    root_cause="manual_console_change",
                ))
    return events


def _compare_attributes(resource: Resource, declared: dict, actual: dict) -> list[DriftEvent]:
    events: list[DriftEvent] = []
    try:
        diff = DeepDiff(declared, actual, ignore_order=True, verbose_level=2)
    except Exception:
        return events
    for change_type, changes in diff.items():
        if not isinstance(changes, dict):
            continue
        for path, change in changes.items():
            attr_name = path.replace("root[", "").replace("][", ".").rstrip("']").lstrip("'")
            if isinstance(change, dict) and "old_value" in change:
                old_val, new_val = change["old_value"], change["new_value"]
            else:
                old_val, new_val = declared, actual
            if _check_semantic_equivalence(attr_name, old_val, new_val):
                continue
            severity = _classify_severity(attr_name, resource.resource_type, old_val, new_val)
            events.append(DriftEvent(
                resource_id=resource.id, scan_id=resource.scan_id,
                severity=severity, attribute_name=attr_name,
                declared_value=old_val, actual_value=new_val,
                semantic_equivalent=False, cascade_affected=[],
                root_cause=_infer_root_cause(attr_name, old_val, new_val),
            ))
    return events


def _check_semantic_equivalence(attr_name: str, declared: Any, actual: Any) -> bool:
    if declared == actual:
        return True
    if "cidr" in attr_name.lower():
        try:
            return IPNetwork(declared) == IPNetwork(actual)
        except Exception:
            pass
    if attr_name in ["cidr_ip", "cidr_blocks", "ip_ranges"]:
        if declared == "0.0.0.0/0" and actual == "all":
            return True
        if declared == "all" and actual == "0.0.0.0/0":
            return True
    if "policy" in attr_name.lower():
        try:
            d_json = json.dumps(declared, sort_keys=True, separators=(",", ":"))
            a_json = json.dumps(actual, sort_keys=True, separators=(",", ":"))
            return d_json == a_json
        except (TypeError, ValueError):
            pass
    if "security_group" in attr_name.lower() and isinstance(declared, list):
        try:
            return _normalize_sg_rules(declared) == _normalize_sg_rules(actual)
        except Exception:
            pass
    if attr_name == "tags" and isinstance(declared, dict):
        d_norm = {str(k).lower().strip(): str(v).strip() for k, v in declared.items()}
        a_norm = {str(k).lower().strip(): str(v).strip() for k, v in actual.items()}
        return d_norm == a_norm
    return False


def _normalize_sg_rules(rules: list[dict]) -> list[dict]:
    normalized = []
    for rule in rules:
        norm = {
            "protocol": str(rule.get("IpProtocol", "*")).lower(),
            "from_port": int(rule.get("FromPort", -1)),
            "to_port": int(rule.get("ToPort", -1)),
            "ip_ranges": sorted(rule.get("IpRanges", []), key=lambda x: x.get("CidrIp", "")),
            "ipv6_ranges": sorted(rule.get("Ipv6Ranges", []), key=lambda x: x.get("CidrIpv6", "")),
        }
        normalized.append(norm)
    return sorted(normalized, key=lambda r: (r["from_port"], r["to_port"], r["protocol"]))


def _classify_severity(attr_name: str, resource_type: ResourceType, old: Any, new: Any) -> DriftSeverity:
    attr_lower = attr_name.lower()
    rtype = resource_type.value if hasattr(resource_type, 'value') else str(resource_type)
    security_attrs = ["cidr_ip", "cidr_blocks", "ip_permissions", "ingress", "egress", "publicly_accessible", "public_access", "encryption", "kms_key_id", "policy_document", "trust_policy", "master_user_password", "password", "secret"]
    if any(sa in attr_lower for sa in security_attrs):
        return DriftSeverity.SECURITY
    if resource_type == ResourceType.SECURITY_GROUP and "rule" in attr_lower:
        return DriftSeverity.SECURITY
    if resource_type == ResourceType.S3_BUCKET and "public" in attr_lower:
        return DriftSeverity.SECURITY
    if resource_type == ResourceType.IAM_POLICY and "statement" in attr_lower:
        return DriftSeverity.SECURITY
    functional_attrs = ["instance_type", "vpc_id", "subnet_id", "engine_version", "allocated_storage", "node_count", "desired_capacity"]
    if any(fa in attr_lower for fa in functional_attrs):
        return DriftSeverity.FUNCTIONAL
    cosmetic_attrs = ["tags", "name", "description", "ttl"]
    if any(ca in attr_lower for ca in cosmetic_attrs):
        return DriftSeverity.COSMETIC
    return DriftSeverity.FUNCTIONAL


def _infer_root_cause(attr_name: str, old: Any, new: Any) -> str:
    if "policy" in attr_name.lower():
        return "manual_iam_change"
    if "subnet" in attr_name.lower() or "vpc" in attr_name.lower():
        return "competing_automation"
    if "instance" in attr_name.lower():
        return "manual_console_change"
    return "unknown"
