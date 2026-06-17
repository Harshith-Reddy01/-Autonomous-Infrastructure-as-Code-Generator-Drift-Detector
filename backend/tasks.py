"""Celery background tasks."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from uuid import UUID

from celery import Celery
from celery.schedules import crontab
from sqlalchemy import select

from config import settings
from db import (
    AsyncSessionLocal, CloudAccount, CloudProvider, ComplianceScan,
    Resource, ResourceType, Scan, ScanStatus, User,
)
from terraformer import post_process_terraform, run_terraformer
from providers import ProviderRegistry

logger = logging.getLogger(__name__)

celery_app = Celery(
    "iac-drift-detector",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)

celery_app.conf.update(
    task_serializer="json", accept_content=["json"], result_serializer="json",
    timezone="UTC", enable_utc=True,
    task_time_limit=settings.celery_task_time_limit,
    task_soft_time_limit=settings.celery_task_soft_time_limit,
    task_routes={
        "tasks.scan_account_task": {"queue": "high_priority"},
        "tasks.drift_check_task": {"queue": "default"},
        "tasks.compliance_scan_task": {"queue": "low"},
    },
    beat_schedule={
        "drift-check-periodic": {"task": "tasks.drift_check_task", "schedule": float(settings.drift_interval_minutes * 60)},
        "compliance-scan-daily": {"task": "tasks.compliance_scan_all", "schedule": crontab(hour=2, minute=0)},
        "full-drift-scan-daily": {"task": "tasks.drift_check_task", "schedule": crontab(hour=3, minute=0), "kwargs": {"full_scan": True}},
    },
)


@celery_app.task(name="tasks.scan_account_task", bind=True, max_retries=3)
def scan_account_task(self, scan_id: str):
    return asyncio.run(_async_scan_account(UUID(scan_id)))


async def _async_scan_account(scan_id: UUID):
    async with AsyncSessionLocal() as db:
        scan = (await db.execute(select(Scan).where(Scan.id == scan_id))).scalar_one_or_none()
        if not scan:
            return {"status": "not_found"}
        scan.status = ScanStatus.RUNNING
        scan.started_at = datetime.utcnow()
        await db.commit()
        account = (await db.execute(select(CloudAccount).where(CloudAccount.id == scan.cloud_account_id))).scalar_one_or_none()
        if not account:
            scan.status = ScanStatus.FAILED
            scan.error_message = "Account not found"
            await db.commit()
            return {"status": "account_not_found"}
        try:
            output_dir = f"{settings.terraformer_output_dir}/{scan_id}"
            await run_terraformer(scan.provider, ["vpc", "subnet", "security_group", "iam_role", "rds", "s3"], scan.regions, output_dir)
            scan.output_dir = output_dir
            await post_process_terraform(output_dir)
            provider = ProviderRegistry.get(scan.provider)
            total = 0
            for region in scan.regions:
                resources = await provider.list_resources(account.account_id, region)
                for r in resources:
                    rtype = _map_resource_type(r.get("type", ""))
                    resource = Resource(
                        scan_id=scan.id, cloud_account_id=account.id, provider=scan.provider,
                        resource_type=rtype, external_id=r["external_id"], name=r.get("name", "unknown"),
                        region=region, attributes=r.get("attributes", {}), tags=r.get("tags", {}),
                    )
                    db.add(resource)
                total += len(resources)
            scan.resource_count = total
            scan.status = ScanStatus.COMPLETED
            scan.completed_at = datetime.utcnow()
            await db.commit()
            return {"status": "completed", "resource_count": total}
        except Exception as e:
            logger.exception(f"Scan {scan_id} failed")
            scan.status = ScanStatus.FAILED
            scan.error_message = str(e)[:500]
            await db.commit()
            return {"status": "failed", "error": str(e)[:500]}


def _map_resource_type(raw_type: str) -> ResourceType:
    mapping = {
        "vpc": ResourceType.VPC, "subnet": ResourceType.SUBNET,
        "security_group": ResourceType.SECURITY_GROUP, "iam_role": ResourceType.IAM_ROLE,
        "iam_policy": ResourceType.IAM_POLICY, "ec2_instance": ResourceType.EC2_INSTANCE,
        "rds_instance": ResourceType.RDS_INSTANCE, "s3_bucket": ResourceType.S3_BUCKET,
        "load_balancer": ResourceType.LOAD_BALANCER, "lambda": ResourceType.LAMBDA,
        "eks_cluster": ResourceType.EKS_CLUSTER, "gke_cluster": ResourceType.GKE_CLUSTER,
        "aks_cluster": ResourceType.AKS_CLUSTER, "virtual_network": ResourceType.VIRTUAL_NETWORK,
        "network_security_group": ResourceType.NETWORK_SECURITY_GROUP, "vm": ResourceType.VM,
        "sql_database": ResourceType.SQL_DATABASE, "storage_account": ResourceType.STORAGE_ACCOUNT,
        "firewall": ResourceType.FIREWALL, "compute_instance": ResourceType.COMPUTE_INSTANCE,
        "sql_instance": ResourceType.SQL_INSTANCE, "storage_bucket": ResourceType.STORAGE_BUCKET,
        "service_account": ResourceType.SERVICE_ACCOUNT, "cloud_function": ResourceType.CLOUD_FUNCTION,
        "managed_identity": ResourceType.MANAGED_IDENTITY, "function_app": ResourceType.FUNCTION_APP,
    }
    return mapping.get(raw_type.lower(), ResourceType.OTHER)


@celery_app.task(name="tasks.drift_check_task", bind=True)
def drift_check_task(self, full_scan: bool = False):
    return asyncio.run(_async_drift_check(full_scan))


async def _async_drift_check(full_scan: bool):
    from drift import compare_state_live
    async with AsyncSessionLocal() as db:
        events = await compare_state_live(db, incremental=not full_scan)
        return {"status": "completed", "drift_events": len(events)}


@celery_app.task(name="tasks.compliance_scan_task", bind=True)
def compliance_scan_task(self, scan_id: str):
    return asyncio.run(_async_compliance_scan(UUID(scan_id)))


async def _async_compliance_scan(scan_id: UUID):
    from compliance import evaluate_compliance
    async with AsyncSessionLocal() as db:
        scan = (await db.execute(select(ComplianceScan).where(ComplianceScan.id == scan_id))).scalar_one_or_none()
        if not scan:
            return {"status": "not_found"}
        scan.status = ScanStatus.RUNNING
        scan.started_at = datetime.utcnow()
        await db.commit()
        try:
            score = await evaluate_compliance(db, scan)
            scan.score = score
            scan.status = ScanStatus.COMPLETED
            scan.completed_at = datetime.utcnow()
            await db.commit()
            return {"status": "completed", "score": score}
        except Exception as e:
            scan.status = ScanStatus.FAILED
            await db.commit()
            return {"status": "failed", "error": str(e)[:500]}


@celery_app.task(name="tasks.compliance_scan_all")
def compliance_scan_all():
    return asyncio.run(_async_compliance_scan_all())


async def _async_compliance_scan_all():
    async with AsyncSessionLocal() as db:
        accounts = (await db.execute(select(CloudAccount).where(CloudAccount.is_active == True))).scalars().all()
        ids = []
        for acc in accounts:
            cs = ComplianceScan(cloud_account_id=acc.id, provider=acc.provider, framework=f"cis-{acc.provider.value}-2.0", status=ScanStatus.PENDING)
            db.add(cs)
            await db.commit()
            await db.refresh(cs)
            compliance_scan_task.delay(str(cs.id))
            ids.append(str(cs.id))
        return {"scans_triggered": ids}


def scan_aws():
    return asyncio.run(_trigger_scan(CloudProvider.AWS))


def scan_gcp():
    return asyncio.run(_trigger_scan(CloudProvider.GCP))


def scan_azure():
    return asyncio.run(_trigger_scan(CloudProvider.AZURE))


async def _trigger_scan(provider: CloudProvider):
    async with AsyncSessionLocal() as db:
        accounts = (await db.execute(select(CloudAccount).where(CloudAccount.provider == provider))).scalars().all()
        for acc in accounts:
            scan = Scan(cloud_account_id=acc.id, provider=provider, status=ScanStatus.PENDING, scan_type="full", regions=acc.regions or ["us-east-1"])
            db.add(scan)
            await db.commit()
            await db.refresh(scan)
            scan_account_task.delay(str(scan.id))
            return str(scan.id)
    return None
