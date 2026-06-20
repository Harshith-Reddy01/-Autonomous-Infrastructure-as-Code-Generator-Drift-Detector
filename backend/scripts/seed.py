"""Seed demo data into the database - comprehensive seed for all features."""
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
    AsyncSessionLocal, AuditLog, CloudAccount, CloudProvider, ComplianceFinding,
    ComplianceScan, ComplianceStatus, DriftEvent, DriftSeverity, GeneratedIaC,
    Policy, Relationship, Resource, ResourceType, Scan, ScanStatus,
    StateSnapshot, StateDiff, BlastRadiusResult, CostEstimate,
    ApprovalRequest, ApprovalComment, ApprovalStatus, User,
)
from sqlalchemy import select
 
 
# ─── helpers ──────────────────────────────────────────────────────────────────
 
def _ago(days=0, hours=0, minutes=0) -> datetime:
    return datetime.utcnow() - timedelta(days=days, hours=hours, minutes=minutes)
 
 
async def _get_or_create(db, model, filter_kwargs, create_kwargs):
    """Return existing row or create a new one."""
    conditions = [getattr(model, k) == v for k, v in filter_kwargs.items()]
    stmt = select(model)
    for c in conditions:
        stmt = stmt.where(c)
    obj = (await db.execute(stmt)).scalar_one_or_none()
    if not obj:
        obj = model(**filter_kwargs, **create_kwargs)
        db.add(obj)
        await db.flush()
        await db.refresh(obj)
    return obj
 
 
# ─── main seed ────────────────────────────────────────────────────────────────
 
async def seed():
    async with AsyncSessionLocal() as db:
 
        # ── 1. Users ──────────────────────────────────────────────────────────
        print("Seeding users...")
        user_rows = [
            ("admin",    "admin@iac.local",    "admin",    "admin"),
            ("operator", "operator@iac.local", "operator", "operator"),
            ("viewer",   "viewer@iac.local",   "viewer",   "viewer"),
            ("auditor",  "auditor@iac.local",  "auditor",  "auditor"),
        ]
        users = {}
        for username, email, password, role in user_rows:
            u = await _get_or_create(
                db, User,
                {"username": username},
                {"email": email, "hashed_password": hash_password(password),
                 "role": role, "is_active": True},
            )
            users[username] = u
        await db.commit()
 
        # ── 2. Cloud accounts ─────────────────────────────────────────────────
        print("Seeding cloud accounts...")
        acc_rows = [
            (CloudProvider.AWS,   "000000000000",                        "aws-prod",   ["us-east-1", "eu-west-1"]),
            (CloudProvider.AWS,   "111111111111",                        "aws-staging",["us-west-2"]),
            (CloudProvider.GCP,   "local-project",                       "gcp-prod",   ["us-central1"]),
            (CloudProvider.AZURE, "00000000-0000-0000-0000-000000000000","azure-prod", ["eastus"]),
        ]
        accounts = []
        for provider, account_id, alias, regions in acc_rows:
            acc = await _get_or_create(
                db, CloudAccount,
                {"provider": provider, "account_id": account_id},
                {"alias": alias, "regions": regions, "is_active": True,
                 "last_scan_at": _ago(hours=1)},
            )
            accounts.append(acc)
        await db.commit()
 
        aws_prod    = accounts[0]
        aws_staging = accounts[1]
        gcp_prod    = accounts[2]
        azure_prod  = accounts[3]
 
        # ── 3. Scans ──────────────────────────────────────────────────────────
        print("Seeding scans...")
 
        async def make_scan(acc, scan_type, started_ago_h, completed_ago_h,
                            resource_count, status=ScanStatus.COMPLETED):
            s = Scan(
                cloud_account_id=acc.id,
                provider=acc.provider,
                status=status,
                scan_type=scan_type,
                regions=acc.regions or ["us-east-1"],
                resource_count=resource_count,
                started_at=_ago(hours=started_ago_h),
                completed_at=_ago(hours=completed_ago_h),
                initiator="seed",
            )
            db.add(s)
            await db.flush()
            await db.refresh(s)
            return s
 
        scan_aws_prod_1  = await make_scan(aws_prod,    "full",   25, 24,  42)
        scan_aws_prod_2  = await make_scan(aws_prod,    "full",    2,  1,  45)
        scan_aws_stage   = await make_scan(aws_staging, "full",   10,  9,  18)
        scan_gcp         = await make_scan(gcp_prod,    "full",    5,  4,  22)
        scan_azure       = await make_scan(azure_prod,  "full",    3,  2,  15)
        await db.commit()
 
        # ── 4. Resources ──────────────────────────────────────────────────────
        print("Seeding resources...")
 
        # Insert resources using raw SQL to bypass asyncpg insertmanyvalues
        # batch optimisation which sends Python enum NAMEs (uppercase) instead
        # of Postgres enum VALUEs (lowercase), causing InvalidTextRepresentationError.
        # Use CAST(x AS type) syntax — asyncpg uses $1/$2 positional params so
        # the :: cast operator cannot be mixed with named :param style.
        async def add_resources(scan, acc, resource_defs):
            from sqlalchemy import text
            from sqlalchemy import select as _sel
            import json as _json
            result = []
            region = acc.regions[0] if acc.regions else "us-east-1"
            prov_val = acc.provider.value if hasattr(acc.provider, "value") else acc.provider
            tags = _json.dumps({"Environment": "prod", "Owner": "platform", "ManagedBy": "terraform"})
            for ext_id, name, rtype, attrs, cost in resource_defs:
                rtype_val = rtype.value if hasattr(rtype, "value") else rtype
                rid = str(uuid4())
                await db.execute(text("""
                    INSERT INTO resources
                        (id, scan_id, cloud_account_id, provider, resource_type,
                         external_id, name, region, attributes, tags, monthly_cost)
                    VALUES (
                        CAST(:id      AS uuid),
                        CAST(:scan_id AS uuid),
                        CAST(:acc_id  AS uuid),
                        :prov,
                        :rtype,
                        :ext_id, :name, :region,
                        CAST(:attrs   AS jsonb),
                        CAST(:tags    AS jsonb),
                        :cost
                    )
                """), {
                    "id":      rid,
                    "scan_id": str(scan.id),
                    "acc_id":  str(acc.id),
                    "prov":    prov_val,
                    "rtype":   rtype_val,
                    "ext_id":  ext_id,
                    "name":    name,
                    "region":  region,
                    "attrs":   _json.dumps(attrs),
                    "tags":    tags,
                    "cost":    cost,
                })
                r = (await db.execute(_sel(Resource).where(Resource.id == rid))).scalar_one()
                result.append(r)
            await db.commit()
            return result
 
        aws_prod_resources = await add_resources(scan_aws_prod_2, aws_prod, [
            ("vpc-0a1b2c",      "main-vpc",          ResourceType.VPC,            {"cidr_block": "10.0.0.0/16", "enable_dns": True},                        0.0),
            ("igw-0a1b2c",      "main-igw",          ResourceType.INTERNET_GATEWAY,{"attached": True},                                                      0.0),
            ("ngw-0a1b2c",      "nat-gw-1",          ResourceType.NAT_GATEWAY,    {"public_ip": "3.4.5.6"},                                                 32.4),
            ("rtb-public",      "public-rt",         ResourceType.ROUTE_TABLE,    {"routes": [{"dst": "0.0.0.0/0", "via": "igw"}]},                          0.0),
            ("rtb-private",     "private-rt",        ResourceType.ROUTE_TABLE,    {"routes": [{"dst": "0.0.0.0/0", "via": "ngw"}]},                          0.0),
            ("subnet-pub-1",    "public-subnet-1",   ResourceType.SUBNET,         {"cidr_block": "10.0.1.0/24", "az": "us-east-1a", "public": True},         0.0),
            ("subnet-pub-2",    "public-subnet-2",   ResourceType.SUBNET,         {"cidr_block": "10.0.2.0/24", "az": "us-east-1b", "public": True},         0.0),
            ("subnet-priv-1",   "private-subnet-1",  ResourceType.SUBNET,         {"cidr_block": "10.0.3.0/24", "az": "us-east-1a", "public": False},        0.0),
            ("subnet-priv-2",   "private-subnet-2",  ResourceType.SUBNET,         {"cidr_block": "10.0.4.0/24", "az": "us-east-1b", "public": False},        0.0),
            ("sg-web",          "web-sg",            ResourceType.SECURITY_GROUP, {"ingress": [{"port": 443, "cidr": "0.0.0.0/0"}, {"port": 80, "cidr": "0.0.0.0/0"}]}, 0.0),
            ("sg-app",          "app-sg",            ResourceType.SECURITY_GROUP, {"ingress": [{"port": 8080, "cidr": "10.0.0.0/8"}]},                        0.0),
            ("sg-db",           "db-sg",             ResourceType.SECURITY_GROUP, {"ingress": [{"port": 5432, "cidr": "10.0.0.0/8"}]},                        0.0),
            ("i-web-1",         "web-server-1",      ResourceType.EC2_INSTANCE,   {"instance_type": "t3.medium", "ami": "ami-0abc123", "az": "us-east-1a"},  33.58),
            ("i-web-2",         "web-server-2",      ResourceType.EC2_INSTANCE,   {"instance_type": "t3.medium", "ami": "ami-0abc123", "az": "us-east-1b"},  33.58),
            ("i-app-1",         "app-server-1",      ResourceType.EC2_INSTANCE,   {"instance_type": "t3.large",  "ami": "ami-0abc123", "az": "us-east-1a"},  60.74),
            ("i-app-2",         "app-server-2",      ResourceType.EC2_INSTANCE,   {"instance_type": "t3.large",  "ami": "ami-0abc123", "az": "us-east-1b"},  60.74),
            ("alb-main",        "main-alb",          ResourceType.LOAD_BALANCER,  {"scheme": "internet-facing", "type": "application"},                      18.0),
            ("db-prod-main",    "prod-postgres",     ResourceType.RDS_INSTANCE,   {"engine": "postgres14", "multi_az": True, "encrypted": True, "instance_class": "db.t3.medium"}, 96.72),
            ("db-prod-replica", "prod-postgres-ro",  ResourceType.RDS_INSTANCE,   {"engine": "postgres14", "multi_az": False, "read_replica": True},         48.36),
            ("bucket-assets",   "static-assets",     ResourceType.S3_BUCKET,      {"versioning": True, "encryption": "AES256", "public_access_block": True}, 4.22),
            ("bucket-logs",     "app-logs",          ResourceType.S3_BUCKET,      {"versioning": False, "encryption": "AES256", "lifecycle": True},           1.15),
            ("bucket-backups",  "db-backups",        ResourceType.S3_BUCKET,      {"versioning": True, "encryption": "aws:kms"},                              2.88),
            ("role-web",        "WebAppRole",        ResourceType.IAM_ROLE,       {"max_session": 3600},                                                       0.0),
            ("role-rds",        "RDSMonitoringRole", ResourceType.IAM_ROLE,       {"managed_policies": ["AmazonRDSEnhancedMonitoringRole"]},                   0.0),
            ("fn-api",          "api-handler",       ResourceType.LAMBDA,         {"runtime": "python3.11", "memory": 512, "timeout": 30},                    1.40),
            ("fn-worker",       "bg-worker",         ResourceType.LAMBDA,         {"runtime": "python3.11", "memory": 1024, "timeout": 300},                  3.20),
            ("kms-main",        "app-kms-key",       ResourceType.KMS_KEY,        {"rotation_enabled": True, "key_usage": "ENCRYPT_DECRYPT"},                 1.00),
            ("eks-main",        "prod-cluster",      ResourceType.EKS_CLUSTER,    {"version": "1.29", "node_groups": 2},                                    144.00),
        ])
        await db.commit()
 
        aws_stage_resources = await add_resources(scan_aws_stage, aws_staging, [
            ("vpc-stage",    "staging-vpc",      ResourceType.VPC,           {"cidr_block": "10.1.0.0/16"},                   0.0),
            ("sg-stage-web", "stage-web-sg",     ResourceType.SECURITY_GROUP,{"ingress": [{"port": 443}]},                    0.0),
            ("i-stage-1",    "staging-server-1", ResourceType.EC2_INSTANCE,  {"instance_type": "t3.small"},                  16.79),
            ("db-stage",     "staging-db",       ResourceType.RDS_INSTANCE,  {"engine": "postgres14", "multi_az": False},    24.82),
            ("bucket-stage", "staging-data",     ResourceType.S3_BUCKET,     {"versioning": True},                            0.50),
        ])
        await db.commit()
 
        gcp_resources = await add_resources(scan_gcp, gcp_prod, [
            ("vpc-gcp-main",  "gcp-main-vpc",    ResourceType.VIRTUAL_NETWORK, {"auto_create_subnetworks": False},             0.0),
            ("vm-gcp-1",      "gcp-web-vm-1",    ResourceType.COMPUTE_INSTANCE,{"machine_type": "n2-standard-2"},             48.54),
            ("gke-prod",      "gcp-gke-cluster", ResourceType.GKE_CLUSTER,    {"node_count": 3, "version": "1.29"},          210.0),
            ("sql-gcp",       "gcp-postgres",    ResourceType.SQL_INSTANCE,   {"tier": "db-g1-small", "ha": True},            55.0),
            ("gcs-assets",    "gcp-assets",      ResourceType.STORAGE_BUCKET, {"location": "US", "storage_class": "STANDARD"},1.20),
            ("sa-gcp-app",    "gcp-app-sa",      ResourceType.SERVICE_ACCOUNT,{"display_name": "App Service Account"},        0.0),
        ])
        await db.commit()
 
        azure_resources = await add_resources(scan_azure, azure_prod, [
            ("vnet-azure",    "azure-main-vnet",  ResourceType.VIRTUAL_NETWORK,       {"address_space": "10.2.0.0/16"},        0.0),
            ("nsg-azure-web", "azure-web-nsg",    ResourceType.NETWORK_SECURITY_GROUP,{"security_rules": 3},                  0.0),
            ("vm-azure-1",    "azure-vm-1",       ResourceType.VM,                    {"size": "Standard_B2s"},               35.04),
            ("aks-azure",     "azure-aks",        ResourceType.AKS_CLUSTER,           {"node_count": 2, "version": "1.29"},  140.0),
            ("sql-azure",     "azure-sql",        ResourceType.SQL_DATABASE,          {"tier": "Standard", "dtu": 10},        15.03),
            ("stor-azure",    "azure-storage",    ResourceType.STORAGE_ACCOUNT,       {"replication": "LRS"},                  2.50),
        ])
        await db.commit()
 
        # ── 5. Topology relationships ─────────────────────────────────────────
        print("Seeding topology relationships...")
 
        def rmap(resources):
            return {r.name: r for r in resources}
 
        rm = rmap(aws_prod_resources)
 
        rel_defs = [
            ("main-vpc",        "public-subnet-1",  "contains"),
            ("main-vpc",        "public-subnet-2",  "contains"),
            ("main-vpc",        "private-subnet-1", "contains"),
            ("main-vpc",        "private-subnet-2", "contains"),
            ("main-vpc",        "main-igw",         "has_gateway"),
            ("main-vpc",        "nat-gw-1",         "has_nat"),
            ("main-alb",        "web-server-1",     "routes_to"),
            ("main-alb",        "web-server-2",     "routes_to"),
            ("web-server-1",    "app-server-1",     "connects_to"),
            ("web-server-2",    "app-server-2",     "connects_to"),
            ("app-server-1",    "prod-postgres",    "connects_to"),
            ("app-server-2",    "prod-postgres",    "connects_to"),
            ("app-server-1",    "prod-postgres-ro", "connects_to"),
            ("prod-postgres",   "prod-postgres-ro", "replicates_to"),
            ("app-server-1",    "api-handler",      "invokes"),
            ("app-server-2",    "bg-worker",        "invokes"),
            ("web-server-1",    "web-sg",           "uses_sg"),
            ("app-server-1",    "app-sg",           "uses_sg"),
            ("prod-postgres",   "db-sg",            "uses_sg"),
            ("prod-postgres",   "app-kms-key",      "encrypted_by"),
            ("prod-cluster",    "private-subnet-1", "deployed_in"),
            ("prod-cluster",    "private-subnet-2", "deployed_in"),
            ("WebAppRole",      "api-handler",      "assumed_by"),
            ("WebAppRole",      "static-assets",    "accesses"),
            ("WebAppRole",      "app-logs",         "writes_to"),
        ]
 
        for src_name, tgt_name, rel_type in rel_defs:
            src = rm.get(src_name)
            tgt = rm.get(tgt_name)
            if src and tgt:
                rel = Relationship(
                    source_id=src.id,
                    target_id=tgt.id,
                    relationship_type=rel_type,
                    edge_features={"weight": 1.0, "bidirectional": False},
                )
                db.add(rel)
        await db.commit()
 
        # ── 6. Cost estimates ─────────────────────────────────────────────────
        print("Seeding cost estimates...")
 
        cost_rows = [
            # (plan_id, resource, current, projected, breakdown)
            ("plan-eks-upgrade",  rm.get("prod-cluster"),      144.00, 288.00,  {"compute": 180.0, "networking": 60.0, "storage": 48.0}),
            ("plan-rds-scale",    rm.get("prod-postgres"),      96.72, 144.50,  {"instance": 110.0, "storage": 34.5}),
            ("plan-add-nat",      rm.get("nat-gw-1"),           32.40,  64.80,  {"hourly": 48.0, "data_processing": 16.8}),
            ("plan-lambda-mem",   rm.get("api-handler"),         1.40,   2.80,  {"requests": 0.8, "duration": 2.0}),
            (None,                rm.get("static-assets"),       4.22,   4.22,  {"storage": 3.0, "requests": 1.22}),
            (None,                rm.get("app-logs"),            1.15,   1.15,  {"storage": 1.15}),
            (None,                rm.get("web-server-1"),       33.58,  33.58,  {"instance": 33.58}),
            (None,                rm.get("web-server-2"),       33.58,  33.58,  {"instance": 33.58}),
            (None,                rm.get("app-server-1"),       60.74,  60.74,  {"instance": 60.74}),
            (None,                rm.get("app-server-2"),       60.74,  60.74,  {"instance": 60.74}),
        ]
 
        cost_objects = []
        for plan_id, resource, current, projected, breakdown in cost_rows:
            ce = CostEstimate(
                plan_id=plan_id,
                resource_id=resource.id if resource else None,
                current_monthly=current,
                projected_monthly=projected,
                monthly_delta=round(projected - current, 2),
                breakdown=breakdown,
                currency="USD",
                source="seed",
            )
            db.add(ce)
            cost_objects.append(ce)
        await db.flush()
        for ce in cost_objects:
            await db.refresh(ce)
        await db.commit()
 
        # ── 7. Blast radius results ───────────────────────────────────────────
        print("Seeding blast radius results...")
 
        blast_rows = [
            (
                "plan-eks-upgrade",
                [
                    {"resource_id": str(rm["prod-cluster"].id),    "name": "prod-cluster",    "type": "eks_cluster",    "impact": "direct",   "risk": "high"},
                    {"resource_id": str(rm["app-server-1"].id),    "name": "app-server-1",    "type": "ec2_instance",   "impact": "indirect", "risk": "medium"},
                    {"resource_id": str(rm["app-server-2"].id),    "name": "app-server-2",    "type": "ec2_instance",   "impact": "indirect", "risk": "medium"},
                    {"resource_id": str(rm["private-subnet-1"].id),"name": "private-subnet-1","type": "subnet",          "impact": "indirect", "risk": "low"},
                    {"resource_id": str(rm["private-subnet-2"].id),"name": "private-subnet-2","type": "subnet",          "impact": "indirect", "risk": "low"},
                ],
                0.87, "Upgrading EKS to 1.30 will trigger rolling node replacement. App servers connecting via internal LB may experience brief disruption.",
            ),
            (
                "plan-rds-scale",
                [
                    {"resource_id": str(rm["prod-postgres"].id),   "name": "prod-postgres",   "type": "rds_instance",   "impact": "direct",   "risk": "high"},
                    {"resource_id": str(rm["prod-postgres-ro"].id),"name": "prod-postgres-ro","type": "rds_instance",   "impact": "direct",   "risk": "medium"},
                    {"resource_id": str(rm["app-server-1"].id),    "name": "app-server-1",    "type": "ec2_instance",   "impact": "indirect", "risk": "medium"},
                    {"resource_id": str(rm["app-server-2"].id),    "name": "app-server-2",    "type": "ec2_instance",   "impact": "indirect", "risk": "medium"},
                    {"resource_id": str(rm["api-handler"].id),     "name": "api-handler",     "type": "lambda",         "impact": "indirect", "risk": "low"},
                ],
                0.92, "RDS instance class change requires a reboot (~60s downtime). Read replica will resync. App servers and lambdas will experience DB connection errors during the window.",
            ),
            (
                "plan-add-nat",
                [
                    {"resource_id": str(rm["nat-gw-1"].id),        "name": "nat-gw-1",        "type": "nat_gateway",    "impact": "direct",   "risk": "low"},
                    {"resource_id": str(rm["private-subnet-1"].id),"name": "private-subnet-1","type": "subnet",          "impact": "indirect", "risk": "low"},
                ],
                0.75, "Adding a second NAT gateway for HA. No downtime expected; route table updates are atomic.",
            ),
        ]
 
        blast_objects = {}
        for plan_id, affected, confidence, summary in blast_rows:
            br = BlastRadiusResult(
                plan_id=plan_id,
                affected_resources=affected,
                graph_size=len(affected),
                model_version="gnn-v1.2",
                confidence=confidence,
                summary=summary,
                cost_impact={"estimated_change": "+15%", "currency": "USD"},
            )
            db.add(br)
            blast_objects[plan_id] = br
        await db.flush()
        for br in blast_objects.values():
            await db.refresh(br)
        await db.commit()
 
        # ── 8. Approvals ──────────────────────────────────────────────────────
        print("Seeding approvals...")
 
        approval_defs = [
            (
                "plan-eks-upgrade",
                "EKS Cluster Upgrade to 1.30",
                "Upgrade prod-cluster from Kubernetes 1.29 to 1.30. Includes node group rolling replacement.",
                {"changes": [{"type": "update", "resource": "prod-cluster", "field": "version", "from": "1.29", "to": "1.30"}]},
                ApprovalStatus.PENDING,
                "operator",
                None, None, None,
            ),
            (
                "plan-rds-scale",
                "RDS Scale-Up for Prod Postgres",
                "Scale prod-postgres from db.t3.medium to db.t3.large due to CPU saturation.",
                {"changes": [{"type": "update", "resource": "prod-postgres", "field": "instance_class", "from": "db.t3.medium", "to": "db.t3.large"}]},
                ApprovalStatus.APPROVED,
                "operator",
                "admin",
                "Approved after reviewing metrics. Schedule during maintenance window Sunday 02:00 UTC.",
                _ago(days=2),
            ),
            (
                "plan-add-nat",
                "Add Second NAT Gateway for HA",
                "Add nat-gw-2 in us-east-1b to eliminate single point of failure on outbound traffic.",
                {"changes": [{"type": "create", "resource": "nat-gw-2", "type_str": "aws_nat_gateway"}]},
                ApprovalStatus.REJECTED,
                "operator",
                "admin",
                "Please attach cost estimate and confirm the AZ placement matches the private subnets.",
                _ago(days=1),
            ),
            (
                "plan-lambda-mem",
                "Increase Lambda Memory for API Handler",
                "Bump api-handler memory from 512MB to 1024MB to reduce p95 latency.",
                {"changes": [{"type": "update", "resource": "api-handler", "field": "memory_size", "from": 512, "to": 1024}]},
                ApprovalStatus.REJECTED,
                "viewer",
                "admin",
                "No latency data provided. Re-submit with CloudWatch p95/p99 metrics showing the issue.",
                _ago(days=5),
            ),
            (
                "plan-s3-lifecycle",
                "Add S3 Lifecycle Policy to app-logs",
                "Transition objects > 30 days to GLACIER, expire after 365 days.",
                {"changes": [{"type": "update", "resource": "app-logs", "field": "lifecycle_rules", "from": [], "to": [{"transition": "GLACIER", "days": 30}, {"expiration": 365}]}]},
                ApprovalStatus.PENDING,
                "operator",
                None, None, None,
            ),
        ]
 
        approval_objects = {}
        for (plan_id, title, desc, plan_data, status,
             requested_by, reviewed_by, review_comments, decision_at) in approval_defs:
            br = blast_objects.get(plan_id)
            ce_match = next((c for c in cost_objects if c.plan_id == plan_id), None)
            _affected = len(br.affected_resources) if br else 1
            _risk = "HIGH" if br and br.confidence > 0.85 else "MEDIUM"
            _cost_part = f"Estimated cost delta: ${ce_match.monthly_delta:+.2f}/mo." if ce_match else "No cost data available."
            llm_summary = (
                f"AI Analysis: This change affects {_affected} resource(s). "
                f"Risk level: {_risk}. "
                f"{_cost_part}"
            )
            ar = ApprovalRequest(
                plan_id=plan_id,
                title=title,
                description=desc,
                plan_data=plan_data,
                blast_radius_id=br.id if br else None,
                cost_estimate_id=ce_match.id if ce_match else None,
                llm_summary=llm_summary,
                status=status,
                requested_by=requested_by,
                reviewed_by=reviewed_by,
                review_comments=review_comments,
                decision_at=decision_at,
                created_at=_ago(days=3),
            )
            db.add(ar)
            approval_objects[plan_id] = ar
        await db.flush()
        for ar in approval_objects.values():
            await db.refresh(ar)
        await db.commit()
 
        # Approval comments
        comment_defs = [
            ("plan-eks-upgrade", "admin",    "Looks good in staging. Tag me when the maintenance window is confirmed.", _ago(hours=4)),
            ("plan-eks-upgrade", "operator", "Staging upgrade completed with zero downtime. Ready to proceed.", _ago(hours=2)),
            ("plan-rds-scale",   "admin",    "Approved. Coordinate with DB team before executing.", _ago(days=2, hours=3)),
            ("plan-add-nat",     "admin",    "Need cost breakdown per AZ before I can approve this.", _ago(days=1, hours=5)),
            ("plan-add-nat",     "operator", "Adding cost details now, will resubmit.", _ago(days=1, hours=4)),
            ("plan-lambda-mem",  "admin",    "Rejected — insufficient evidence. Please reopen with data.", _ago(days=5, hours=1)),
            ("plan-s3-lifecycle","viewer",   "This will save ~$0.20/mo on storage. Low risk, high value.", _ago(hours=6)),
        ]
        for plan_id, user, comment, created_at in comment_defs:
            ar = approval_objects.get(plan_id)
            if ar:
                ac = ApprovalComment(
                    approval_id=ar.id,
                    user=user,
                    comment=comment,
                    created_at=created_at,
                )
                db.add(ac)
        await db.commit()
 
        # ── 9. Policies ───────────────────────────────────────────────────────
        print("Seeding policies...")
 
        policy_defs = [
            ("no-public-s3",         "Deny Public S3 Buckets",            CloudProvider.AWS,  "critical",
             'package iac.s3\ndeny[msg]{\n  input.resource.type == "aws_s3_bucket"\n  not input.resource.config.public_access_block\n  msg := "S3 bucket must have public access block enabled"\n}'),
            ("imdsv2-required",      "Require IMDSv2 on EC2",             CloudProvider.AWS,  "high",
             'package iac.ec2\ndeny[msg]{\n  input.resource.type == "aws_instance"\n  input.resource.config.metadata_options.http_tokens != "required"\n  msg := "EC2 must enforce IMDSv2"\n}'),
            ("all-encrypted",        "Encryption at Rest Required",       None,               "high",
             'package iac.encryption\ndeny[msg]{\n  types := {"aws_rds_instance","aws_s3_bucket","aws_ebs_volume"}\n  types[input.resource.type]\n  not input.resource.config.encrypted\n  msg := sprintf("Resource %v must be encrypted", [input.resource.name])\n}'),
            ("mfa-delete-s3",        "MFA Delete on Versioned S3",        CloudProvider.AWS,  "medium",
             'package iac.s3_mfa\ndeny[msg]{\n  input.resource.type == "aws_s3_bucket"\n  input.resource.config.versioning.enabled\n  not input.resource.config.versioning.mfa_delete\n  msg := "Versioned S3 bucket must require MFA delete"\n}'),
            ("no-wide-ingress",      "Deny 0.0.0.0/0 Ingress on Non-443", None,               "critical",
             'package iac.sg\ndeny[msg]{\n  input.resource.type == "aws_security_group_rule"\n  input.resource.config.type == "ingress"\n  input.resource.config.cidr_blocks[_] == "0.0.0.0/0"\n  not input.resource.config.from_port == 443\n  msg := "Security group rule must not allow 0.0.0.0/0 except for HTTPS"\n}'),
            ("rds-multi-az",         "RDS Must Use Multi-AZ in Prod",     CloudProvider.AWS,  "high",
             'package iac.rds\ndeny[msg]{\n  input.resource.type == "aws_db_instance"\n  input.resource.tags.Environment == "prod"\n  not input.resource.config.multi_az\n  msg := "Production RDS must be Multi-AZ"\n}'),
            ("kms-rotation",         "KMS Keys Must Have Rotation Enabled",CloudProvider.AWS, "medium",
             'package iac.kms\ndeny[msg]{\n  input.resource.type == "aws_kms_key"\n  not input.resource.config.enable_key_rotation\n  msg := "KMS key must have automatic rotation enabled"\n}'),
            ("gke-private-nodes",    "GKE Clusters Must Use Private Nodes",CloudProvider.GCP,"high",
             'package iac.gke\ndeny[msg]{\n  input.resource.type == "google_container_cluster"\n  not input.resource.config.private_cluster_config.enable_private_nodes\n  msg := "GKE cluster must use private nodes"\n}'),
            ("azure-disk-encryption","Azure VMs Must Use Disk Encryption", CloudProvider.AZURE,"high",
             'package iac.azure_vm\ndeny[msg]{\n  input.resource.type == "azurerm_virtual_machine"\n  not input.resource.config.storage_os_disk.encryption_settings\n  msg := "Azure VM OS disk must be encrypted"\n}'),
            ("no-admin-iam",         "No Wildcard IAM Policies",          CloudProvider.AWS,  "critical",
             'package iac.iam\ndeny[msg]{\n  input.resource.type == "aws_iam_policy"\n  stmt := input.resource.config.policy.Statement[_]\n  stmt.Effect == "Allow"\n  stmt.Action == "*"\n  msg := "IAM policy must not allow wildcard actions"\n}'),
        ]
 
        for pname, pdesc, pprov, psev, rego in policy_defs:
            existing_p = (await db.execute(select(Policy).where(Policy.name == pname))).scalar_one_or_none()
            if not existing_p:
                pol = Policy(
                    name=pname,
                    description=pdesc,
                    provider=pprov if pprov else None,
                    severity=psev,
                    rego_content=rego,
                    enabled=True,
                    version=1,
                    author="admin",
                )
                db.add(pol)
        await db.commit()
 
        # ── 10. Compliance scans & findings ──────────────────────────────────
        print("Seeding compliance...")
 
        comp_scan_defs = [
            (aws_prod,    "cis-aws-2.0",      48, 10, 7,  82.8),
            (aws_prod,    "pci-dss-3.2.1",    35,  5, 10, 87.5),
            (aws_prod,    "soc2-cc",           60,  8, 12, 88.2),
            (aws_staging, "cis-aws-2.0",       30, 14, 6,  68.2),
            (gcp_prod,    "cis-gcp-2.0",       40,  6, 8,  87.0),
            (azure_prod,  "cis-azure-2.0",     35,  9, 5,  79.5),
        ]
 
        comp_scans = []
        for acc, framework, passes, fails, manuals, score in comp_scan_defs:
            cs = ComplianceScan(
                cloud_account_id=acc.id,
                provider=acc.provider,
                framework=framework,
                status=ScanStatus.COMPLETED,
                pass_count=passes,
                fail_count=fails,
                manual_count=manuals,
                score=score,
                started_at=_ago(hours=2),
                completed_at=_ago(hours=1),
            )
            db.add(cs)
            comp_scans.append(cs)
        await db.flush()
        for cs in comp_scans:
            await db.refresh(cs)
        await db.commit()
 
        # Findings for the primary AWS CIS scan
        cis_aws = comp_scans[0]
        cis_findings = [
            ("1.4",   "Root account MFA",                            "critical", ComplianceStatus.PASS,   rm.get("WebAppRole"),     "Root account has MFA enabled."),
            ("1.5",   "Root account hardware MFA",                   "critical", ComplianceStatus.UNKNOWN, None,                     "Verify hardware MFA device on root account."),
            ("1.16",  "No IAM policies directly on users",           "high",     ComplianceStatus.FAIL,   rm.get("WebAppRole"),     "Remove inline IAM policies from users; attach to groups/roles."),
            ("2.1.1", "S3 server-side encryption",                   "high",     ComplianceStatus.PASS,   rm.get("static-assets"), "All S3 buckets are encrypted."),
            ("2.1.2", "S3 bucket public access block",               "high",     ComplianceStatus.FAIL,   rm.get("static-assets"), "Ensure all S3 buckets have Block Public Access settings enabled."),
            ("2.2.1", "EBS default encryption enabled",              "medium",   ComplianceStatus.FAIL,   None,                     "Enable EBS default encryption in all regions."),
            ("3.1",   "CloudTrail enabled in all regions",           "high",     ComplianceStatus.PASS,   None,                     "CloudTrail is active and logging to S3."),
            ("3.3",   "S3 bucket access logging on CloudTrail",      "medium",   ComplianceStatus.PASS,   rm.get("app-logs"),      "Access logging is enabled on the CloudTrail bucket."),
            ("4.1",   "SSH (port 22) not open to 0.0.0.0/0",        "critical", ComplianceStatus.PASS,   rm.get("web-sg"),        "No security groups expose SSH publicly."),
            ("4.2",   "RDP (port 3389) not open to 0.0.0.0/0",      "critical", ComplianceStatus.PASS,   rm.get("web-sg"),        "No security groups expose RDP publicly."),
            ("4.3",   "Security groups do not allow all traffic",    "high",     ComplianceStatus.FAIL,   rm.get("web-sg"),        "web-sg allows inbound HTTP (port 80). Redirect to HTTPS."),
            ("5.1",   "No Network ACLs allow all inbound traffic",   "high",     ComplianceStatus.PASS,   None,                     "Network ACLs are configured appropriately."),
            ("5.4",   "Default security groups restrict all traffic","medium",   ComplianceStatus.FAIL,   None,                     "Default security group in main VPC allows all inbound traffic."),
        ]
 
        for ctrl_id, ctrl_title, sev, status, resource, guidance in cis_findings:
            cf = ComplianceFinding(
                scan_id=cis_aws.id,
                control_id=ctrl_id,
                control_title=ctrl_title,
                severity=sev,
                status=status,
                resource_id=resource.id if resource else None,
                evidence={"automated_check": True, "region": "us-east-1"},
                remediation_guidance=guidance,
            )
            db.add(cf)
 
        # A few findings for GCP
        cis_gcp = comp_scans[4]
        gcp_rm = rmap(gcp_resources)
        for ctrl_id, ctrl_title, sev, status, res_name, guidance in [
            ("6.1.1", "PostgreSQL log_checkpoints flag",        "medium", ComplianceStatus.FAIL,   "gcp-postgres",    "Set log_checkpoints=on on Cloud SQL for PostgreSQL."),
            ("6.2.1", "MySQL local_infile flag disabled",       "medium", ComplianceStatus.PASS,   "gcp-postgres",    "local_infile is disabled on all Cloud SQL instances."),
            ("7.1",   "BigQuery dataset not publicly accessible","high",   ComplianceStatus.PASS,   None,              "No BigQuery datasets are publicly accessible."),
            ("6.6",   "Cloud SQL no public IP",                 "high",   ComplianceStatus.FAIL,   "gcp-postgres",    "Cloud SQL instance has a public IP; switch to private IP only."),
        ]:
            db.add(ComplianceFinding(
                scan_id=cis_gcp.id,
                control_id=ctrl_id,
                control_title=ctrl_title,
                severity=sev,
                status=status,
                resource_id=gcp_rm[res_name].id if res_name and res_name in gcp_rm else None,
                evidence={"automated_check": True},
                remediation_guidance=guidance,
            ))
        await db.commit()
 
        # ── 11. Drift events ─────────────────────────────────────────────────
        print("Seeding drift events...")
 
        drift_defs = [
            # (resource_name, scan, sev, attr, declared, actual, sem_eq, root_cause, remediated)
            ("web-sg",          scan_aws_prod_2, DriftSeverity.SECURITY,   "ingress_rules",     [{"port": 443}], [{"port": 443}, {"port": 80, "cidr": "0.0.0.0/0"}], False, "manual_console_change",   False),
            ("prod-postgres",   scan_aws_prod_2, DriftSeverity.FUNCTIONAL, "instance_class",    "db.t3.medium",  "db.t3.large",                                       False, "emergency_scale_up",      True),
            ("api-handler",     scan_aws_prod_2, DriftSeverity.COSMETIC,   "description",       "API handler",   "API handler (updated)",                             True,  "manual_update",           True),
            ("app-server-1",    scan_aws_prod_2, DriftSeverity.FUNCTIONAL, "instance_type",     "t3.large",      "t3.xlarge",                                         False, "auto_scaling_test",       False),
            ("static-assets",   scan_aws_prod_2, DriftSeverity.SECURITY,   "public_access",     False,           True,                                                False, "accidental_misconfiguration", False),
            ("app-kms-key",     scan_aws_prod_2, DriftSeverity.COSMETIC,   "tags",              {"Owner": "platform"}, {"Owner": "platform", "CostCenter": "ops"},    False, "tagging_policy_update",   True),
            ("prod-cluster",    scan_aws_prod_2, DriftSeverity.FUNCTIONAL, "node_count",        2,               3,                                                   False, "manual_scale_out",        False),
            ("db-sg",           scan_aws_prod_2, DriftSeverity.SECURITY,   "ingress_cidr",      "10.0.0.0/8",    "0.0.0.0/0",                                         False, "manual_console_change",   False),
            # Older scan drift (historical)
            ("web-server-1",    scan_aws_prod_1, DriftSeverity.COSMETIC,   "tags",              {"Env": "prod"}, {"Env": "prod", "Patch": "2024-01"},                 False, "automated_patching",      True),
            ("prod-postgres",   scan_aws_prod_1, DriftSeverity.SECURITY,   "backup_retention",  7,               1,                                                   False, "manual_change",           True),
        ]
 
        for res_name, scan_obj, sev, attr, declared, actual, sem_eq, root_cause, remediated in drift_defs:
            res = rm.get(res_name)
            if res:
                db.add(DriftEvent(
                    resource_id=res.id,
                    scan_id=scan_obj.id,
                    severity=sev,
                    attribute_name=attr,
                    declared_value=declared,
                    actual_value=actual,
                    semantic_equivalent=sem_eq,
                    cascade_affected=[],
                    root_cause=root_cause,
                    remediated=remediated,
                    remediation_plan={"action": "terraform apply", "estimated_minutes": 5} if not remediated else None,
                ))
        await db.commit()
 
        # ── 12. Timeline (state snapshots + diffs) ───────────────────────────
        print("Seeding timeline / state snapshots...")
 
        def make_snapshot_data(resources):
            return {
                "resource_count": len(resources),
                "resources": [
                    {
                        "external_id": r.external_id,
                        "type": r.resource_type.value,
                        "name": r.name,
                        "region": r.region,
                        "attributes": r.attributes,
                        "tags": r.tags,
                    }
                    for r in resources
                ],
            }
 
        snap_defs = [
            # (account, scan, resources, days_ago, changed_by, reason)
            (aws_prod, scan_aws_prod_1, aws_prod_resources[:20],  25, "terraform-ci", "Initial baseline deployment"),
            (aws_prod, scan_aws_prod_1, aws_prod_resources[:24],  20, "operator",     "Added NAT gateway and route tables"),
            (aws_prod, scan_aws_prod_1, aws_prod_resources[:28],  15, "operator",     "EKS cluster provisioned"),
            (aws_prod, scan_aws_prod_2, aws_prod_resources,        1, "terraform-ci", "Full sync after drift remediation"),
        ]
 
        snapshots = []
        for acc, scan_obj, resources, days_ago, changed_by, reason in snap_defs:
            snap = StateSnapshot(
                cloud_account_id=acc.id,
                scan_id=scan_obj.id,
                snapshot_data=make_snapshot_data(resources),
                resource_count=len(resources),
                valid_from=_ago(days=days_ago),
                valid_to=None,
                changed_by=changed_by,
                change_reason=reason,
            )
            db.add(snap)
            snapshots.append(snap)
        await db.flush()
        for s in snapshots:
            await db.refresh(s)
 
        # Close all but the last
        for i in range(len(snapshots) - 1):
            snapshots[i].valid_to = snapshots[i + 1].valid_from
 
        # Create diffs between consecutive snapshots
        for i in range(len(snapshots) - 1):
            prev_data = snapshots[i].snapshot_data
            next_data = snapshots[i + 1].snapshot_data
 
            prev_ids = {r["external_id"] for r in prev_data["resources"]}
            next_ids = {r["external_id"] for r in next_data["resources"]}
 
            added    = len(next_ids - prev_ids)
            removed  = len(prev_ids - next_ids)
            modified = min(len(prev_ids & next_ids), 2)  # simulate a couple modifications
 
            diff_data = {
                "summary": {"added": added, "modified": modified, "removed": removed},
                "added":   [r for r in next_data["resources"] if r["external_id"] in (next_ids - prev_ids)],
                "removed": [r for r in prev_data["resources"] if r["external_id"] in (prev_ids - next_ids)],
                "modified": [],
            }
 
            db.add(StateDiff(
                snapshot_from_id=snapshots[i].id,
                snapshot_to_id=snapshots[i + 1].id,
                diff_data=diff_data,
                resources_added=added,
                resources_modified=modified,
                resources_removed=removed,
            ))
        await db.commit()
 
        # ── 13. Audit log ─────────────────────────────────────────────────────
        print("Seeding audit log...")
 
        audit_entries = [
            (users["admin"].id,    "login",           "user",      str(users["admin"].id),   {"method": "password"},           _ago(days=3)),
            (users["operator"].id, "login",           "user",      str(users["operator"].id),{"method": "password"},           _ago(days=2)),
            (users["operator"].id, "scan_triggered",  "scan",      str(scan_aws_prod_2.id),  {"provider": "aws", "type": "full"}, _ago(hours=3)),
            (users["admin"].id,    "approval_created","approval",  "plan-eks-upgrade",       {"title": "EKS Upgrade"},         _ago(hours=5)),
            (users["admin"].id,    "approval_reviewed","approval", "plan-rds-scale",         {"decision": "approved"},         _ago(days=2)),
            (users["operator"].id, "policy_created",  "policy",    "no-public-s3",           {"severity": "critical"},         _ago(days=7)),
            (users["auditor"].id,  "compliance_scan", "compliance",str(cis_aws.id),          {"framework": "cis-aws-2.0"},     _ago(hours=2)),
            (users["admin"].id,    "drift_remediated","drift",     "prod-postgres",          {"attribute": "instance_class"},  _ago(hours=12)),
        ]
 
        for user_id, action, res_type, res_id, details, created_at in audit_entries:
            db.add(AuditLog(
                user_id=user_id,
                action=action,
                resource_type=res_type,
                resource_id=res_id,
                details=details,
                ip_address="127.0.0.1",
                created_at=created_at,
            ))
        await db.commit()
 
        # ── 14. Generated IaC ─────────────────────────────────────────────────
        print("Seeding generated IaC...")
 
        iac_defs = [
            (
                "req-001",
                "nl",
                "Create a highly available RDS PostgreSQL instance with read replica in us-east-1",
                {
                    "resources": [
                        {"type": "aws_db_instance", "name": "main", "config": {"engine": "postgres14", "multi_az": True}},
                        {"type": "aws_db_instance", "name": "replica", "config": {"replicate_source_db": "main"}},
                    ]
                },
                'resource "aws_db_instance" "main" {\n  engine         = "postgres"\n  engine_version = "14"\n  instance_class = "db.t3.medium"\n  multi_az       = true\n  storage_encrypted = true\n}\n\nresource "aws_db_instance" "replica" {\n  replicate_source_db = aws_db_instance.main.identifier\n  instance_class      = "db.t3.medium"\n}',
                'import * as aws from "@pulumi/aws";\n\nconst mainDb = new aws.rds.Instance("main", {\n  engine: "postgres",\n  engineVersion: "14",\n  instanceClass: "db.t3.medium",\n  multiAz: true,\n  storageEncrypted: true,\n});\n\nconst replica = new aws.rds.Instance("replica", {\n  replicateSourceDb: mainDb.identifier,\n  instanceClass: "db.t3.medium",\n});',
                {"valid": True, "errors": [], "warnings": ["Consider enabling deletion protection for production"]},
                "operator",
            ),
            (
                "req-002",
                "nl",
                "Create an S3 bucket with versioning, encryption, and public access blocked",
                {
                    "resources": [
                        {"type": "aws_s3_bucket", "name": "secure_bucket", "config": {"versioning": True, "encrypted": True, "public_access_block": True}}
                    ]
                },
                'resource "aws_s3_bucket" "secure_bucket" {\n  bucket = "my-secure-bucket"\n}\n\nresource "aws_s3_bucket_versioning" "secure_bucket" {\n  bucket = aws_s3_bucket.secure_bucket.id\n  versioning_configuration { status = "Enabled" }\n}\n\nresource "aws_s3_bucket_server_side_encryption_configuration" "secure_bucket" {\n  bucket = aws_s3_bucket.secure_bucket.id\n  rule { apply_server_side_encryption_by_default { sse_algorithm = "AES256" } }\n}\n\nresource "aws_s3_bucket_public_access_block" "secure_bucket" {\n  bucket                  = aws_s3_bucket.secure_bucket.id\n  block_public_acls       = true\n  block_public_policy     = true\n  ignore_public_acls      = true\n  restrict_public_buckets = true\n}',
                'import * as aws from "@pulumi/aws";\n\nconst bucket = new aws.s3.Bucket("secure-bucket", {\n  versioning: { enabled: true },\n  serverSideEncryptionConfiguration: {\n    rule: { applyServerSideEncryptionByDefault: { sseAlgorithm: "AES256" } }\n  },\n});\n\nnew aws.s3.BucketPublicAccessBlock("secure-bucket-pab", {\n  bucket: bucket.id,\n  blockPublicAcls: true,\n  blockPublicPolicy: true,\n});',
                {"valid": True, "errors": [], "warnings": []},
                "admin",
            ),
        ]
 
        for req_id, source, nl_input, structured, hcl, pulumi_ts, validation, created_by in iac_defs:
            existing_iac = (await db.execute(select(GeneratedIaC).where(GeneratedIaC.request_id == req_id))).scalar_one_or_none()
            if not existing_iac:
                db.add(GeneratedIaC(
                    request_id=req_id,
                    source=source,
                    natural_language_input=nl_input,
                    structured_json=structured,
                    terraform_hcl=hcl,
                    pulumi_typescript=pulumi_ts,
                    validation_report=validation,
                    created_by=created_by,
                ))
        await db.commit()
 
        print("\n✅ Seed complete!")
        print("   Login credentials: admin/admin, operator/operator, viewer/viewer, auditor/auditor")
        print(f"   Cloud accounts : {len(accounts)}")
        print(f"   Scans          : 5")
        print(f"   Resources      : {len(aws_prod_resources) + len(aws_stage_resources) + len(gcp_resources) + len(azure_resources)}")
        print(f"   Topology edges : {len(rel_defs)}")
        print(f"   Cost estimates : {len(cost_rows)}")
        print(f"   Blast radius   : {len(blast_rows)}")
        print(f"   Approvals      : {len(approval_defs)}")
        print(f"   Policies       : {len(policy_defs)}")
        print(f"   Compliance scans: {len(comp_scan_defs)}")
        print(f"   Drift events   : {len(drift_defs)}")
        print(f"   Timeline snaps : {len(snapshots)}")
        print(f"   Generated IaC  : {len(iac_defs)}")
 
 
if __name__ == "__main__":
    asyncio.run(seed())
