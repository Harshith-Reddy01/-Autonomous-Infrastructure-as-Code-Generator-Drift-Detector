"""Seed demo data into the database."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from auth import hash_password
from db import (
    AsyncSessionLocal, CloudAccount, CloudProvider, ComplianceFinding,
    ComplianceScan, ComplianceStatus, DriftEvent, DriftSeverity, GeneratedIaC,
    Policy, Resource, ResourceType, Scan, ScanStatus, User,
)


async def seed():
    async with AsyncSessionLocal() as db:
        print("Seeding users...")
        defaults = [
            ("admin", "admin@iac.local", "admin", "admin"),
            ("operator", "operator@iac.local", "operator", "operator"),
            ("viewer", "viewer@iac.local", "viewer", "viewer"),
            ("auditor", "auditor@iac.local", "auditor", "auditor"),
        ]
        for username, email, password, role in defaults:
            from sqlalchemy import select
            existing = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
            if not existing:
                user = User(username=username, email=email, hashed_password=hash_password(password), role=role, is_active=True)
                db.add(user)
        await db.commit()

        print("Seeding cloud accounts...")
        from sqlalchemy import select
        accounts_data = [
            (CloudProvider.AWS, "000000000000", "localstack-aws", ["us-east-1", "eu-west-1"]),
            (CloudProvider.GCP, "local-project", "localstack-gcp", ["us-central1"]),
            (CloudProvider.AZURE, "00000000-0000-0000-0000-000000000000", "localstack-azure", ["eastus"]),
        ]
        for provider, account_id, alias, regions in accounts_data:
            existing = (await db.execute(select(CloudAccount).where(CloudAccount.provider == provider, CloudAccount.account_id == account_id))).scalar_one_or_none()
            if not existing:
                acc = CloudAccount(provider=provider, account_id=account_id, alias=alias, regions=regions, is_active=True)
                db.add(acc)
        await db.commit()

        print("Seeding sample resources and policies...")
        first_acc = (await db.execute(select(CloudAccount).limit(1))).scalar_one_or_none()
        if first_acc:
            existing_res = (await db.execute(select(Resource).where(Resource.cloud_account_id == first_acc.id).limit(1))).scalar_one_or_none()
            if not existing_res:
                sample_scan = Scan(cloud_account_id=first_acc.id, provider=first_acc.provider, status=ScanStatus.COMPLETED, scan_type="full", regions=first_acc.regions or ["us-east-1"], resource_count=0, started_at=datetime.utcnow() - timedelta(minutes=10), completed_at=datetime.utcnow())
                db.add(sample_scan)
                await db.commit()
                await db.refresh(sample_scan)
                samples = [
                    ("vpc-0a1b2c", "main-vpc", ResourceType.VPC, {"cidr_block": "10.0.0.0/16"}),
                    ("subnet-0a1b2c", "public-1", ResourceType.SUBNET, {"cidr_block": "10.0.1.0/24"}),
                    ("subnet-0a1b2d", "private-1", ResourceType.SUBNET, {"cidr_block": "10.0.2.0/24"}),
                    ("sg-0a1b2c", "web-sg", ResourceType.SECURITY_GROUP, {"ingress": [{"port": 443}]}),
                    ("sg-0a1b2d", "db-sg", ResourceType.SECURITY_GROUP, {"ingress": [{"port": 5432}]}),
                    ("i-0a1b2c", "web-1", ResourceType.EC2_INSTANCE, {"instance_type": "t3.medium"}),
                    ("db-prod-1", "prod-db", ResourceType.RDS_INSTANCE, {"engine": "postgres", "multi_az": True, "encrypted": True}),
                    ("bucket-logs", "app-logs", ResourceType.S3_BUCKET, {"versioning": True, "encryption": "AES256"}),
                    ("role-web", "WebRole", ResourceType.IAM_ROLE, {}),
                    ("fn-api", "api", ResourceType.LAMBDA, {"runtime": "python3.11"}),
                ]
                for ext_id, name, rtype, attrs in samples:
                    res = Resource(scan_id=sample_scan.id, cloud_account_id=first_acc.id, provider=first_acc.provider, resource_type=rtype, external_id=ext_id, name=name, region=first_acc.regions[0] if first_acc.regions else "us-east-1", attributes=attrs, tags={"Environment": "prod", "Owner": "platform"}, monthly_cost=round(50.0 + hash(ext_id) % 500, 2))
                    db.add(res)
                sample_scan.resource_count = len(samples)
                await db.commit()

                from sqlalchemy import select as _sel
                resources = (await db.execute(_sel(Resource).where(Resource.scan_id == sample_scan.id))).scalars().all()
                for i, (sev, attr, declared, actual, sem_eq, root) in enumerate([
                    (DriftSeverity.SECURITY, "cidr_blocks", "10.0.0.0/16", "0.0.0.0/0", True, "manual_console_change"),
                    (DriftSeverity.FUNCTIONAL, "instance_type", "t3.medium", "t3.large", False, "auto_scaling"),
                    (DriftSeverity.COSMETIC, "tags", {"env": "prod"}, {"env": "prod", "team": "platform"}, False, "manual_update"),
                ]):
                    if i < len(resources):
                        db.add(DriftEvent(resource_id=resources[i].id, scan_id=sample_scan.id, severity=sev, attribute_name=attr, declared_value=declared, actual_value=actual, semantic_equivalent=sem_eq, cascade_affected=[], root_cause=root))

                comp_scan = ComplianceScan(cloud_account_id=first_acc.id, provider=first_acc.provider, framework=f"cis-{first_acc.provider.value}-2.0", status=ScanStatus.COMPLETED, pass_count=45, fail_count=8, manual_count=12, score=84.9, started_at=datetime.utcnow() - timedelta(minutes=5), completed_at=datetime.utcnow())
                db.add(comp_scan)
                await db.commit()
                await db.refresh(comp_scan)
                for ctrl_id, title, sev, status in [("1.16", "IAM policies on users", "high", ComplianceStatus.FAIL), ("2.1.1", "S3 encryption", "high", ComplianceStatus.PASS), ("4.1", "SSH not exposed", "critical", ComplianceStatus.PASS)]:
                    db.add(ComplianceFinding(scan_id=comp_scan.id, control_id=ctrl_id, control_title=title, severity=sev, status=status, evidence={"note": "sample"}, remediation_guidance="Review"))
                await db.commit()

        for pname, pdesc, pprov, psev in [("no-public-s3", "Deny public S3", CloudProvider.AWS, "critical"), ("imdsv2-required", "IMDSv2 required", CloudProvider.AWS, "high"), ("all-encrypted", "Encryption required", None, "high")]:
            from sqlalchemy import select as _sel2
            existing_p = (await db.execute(_sel2(Policy).where(Policy.name == pname))).scalar_one_or_none()
            if not existing_p:
                pol = Policy(name=pname, description=pdesc, provider=pprov, severity=psev, rego_content=f"# {pname}\npackage iac.violation\ndeny[msg]{{ msg := \"{pname} violated\" }}", enabled=True, version=1, author="admin")
                db.add(pol)
        await db.commit()
        print("✅ Seed complete. Login: admin/admin")


if __name__ == "__main__":
    asyncio.run(seed())
