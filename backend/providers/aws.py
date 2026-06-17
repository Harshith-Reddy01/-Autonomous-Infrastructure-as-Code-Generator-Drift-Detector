"""AWS provider - live connectivity via boto3."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, ClassVar

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError, NoCredentialsError
from tenacity import retry, stop_after_attempt, wait_exponential

from cache import cache_get, cache_set, key_aws_resource, ttl_for_resource
from config import settings
from db import CloudProvider, ResourceType

from . import BaseProvider, ProviderRegistry

logger = logging.getLogger(__name__)


@ProviderRegistry.register(CloudProvider.AWS)
class AWSProvider(BaseProvider):
    provider_name: ClassVar[CloudProvider] = CloudProvider.AWS

    def __init__(self):
        super().__init__()
        self.enabled = settings.aws_enabled
        self.is_localstack = os.getenv("AWS_ENDPOINT_URL") is not None

    def _get_base_config(self) -> BotoConfig:
        return BotoConfig(
            retries={"max_attempts": settings.aws_max_retries, "mode": "adaptive"},
            connect_timeout=settings.aws_connect_timeout,
            read_timeout=settings.aws_read_timeout,
        )

    def _get_credentials(self, account_id: str | None = None) -> tuple[str, str, str]:
        if account_id and settings.aws_accounts:
            return self._assume_role(account_id)
        if settings.aws_access_key_id:
            return (settings.aws_access_key_id, settings.aws_secret_access_key, settings.aws_session_token)
        return ("", "", "")

    def _assume_role(self, account_id: str) -> tuple[str, str, str]:
        account_config = next(
            (a for a in settings.aws_accounts.split(",") if a.startswith(account_id)),
            None,
        )
        if not account_config:
            raise ValueError(f"No role configured for account {account_id}")
        parts = account_config.split(":")
        _, role_name, external_id = (parts + [None] * 3)[:3]
        role_arn = f"arn:aws:iam::{account_id}:role/{role_name}"

        sts = boto3.client("sts", config=self._get_base_config())
        params = {
            "RoleArn": role_arn,
            "RoleSessionName": settings.aws_session_name,
            "DurationSeconds": settings.aws_session_duration,
        }
        if external_id:
            params["ExternalId"] = external_id
        response = sts.assume_role(**params)
        creds = response["Credentials"]
        return (creds["AccessKeyId"], creds["SecretAccessKey"], creds["SessionToken"])

    def _get_client(self, service: str, account_id: str | None = None, region: str = "us-east-1"):
        access_key, secret_key, session_token = self._get_credentials(account_id)
        kwargs: dict[str, Any] = {
            "service_name": service,
            "region_name": region,
            "config": self._get_base_config(),
        }
        if access_key:
            kwargs["aws_access_key_id"] = access_key
            kwargs["aws_secret_access_key"] = secret_key
            if session_token:
                kwargs["aws_session_token"] = session_token
        endpoint_url = os.getenv("AWS_ENDPOINT_URL")
        if endpoint_url:
            kwargs["endpoint_url"] = endpoint_url
        return boto3.client(**kwargs)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=10))
    async def test_connectivity(self) -> dict[str, Any]:
        if not self.enabled:
            return {"status": "disabled", "message": "AWS_ENABLED=false"}
        accounts = await self.list_accounts()
        total_resources = 0
        account_details = []
        for account in accounts:
            try:
                account_id = account["account_id"]
                for region in settings.aws_regions_list:
                    resources = await self.list_resources(account_id, region)
                    total_resources += len(resources)
                account_details.append({"account_id": account_id, "status": "ok"})
            except Exception as e:
                logger.error(f"AWS test failed for account {account.get('account_id')}: {e}")
                account_details.append({"account_id": account.get("account_id"), "status": "error", "error": str(e)})
        return {
            "status": "ok" if any(a["status"] == "ok" for a in account_details) else "error",
            "account_count": len(accounts),
            "region_count": len(settings.aws_regions_list),
            "resources_found": total_resources,
            "is_localstack": self.is_localstack,
            "accounts": account_details,
        }

    async def list_accounts(self) -> list[dict[str, str]]:
        accounts = []
        if settings.aws_accounts:
            for entry in settings.aws_accounts.split(","):
                parts = entry.split(":")
                if parts:
                    accounts.append({"account_id": parts[0], "role_name": parts[1] if len(parts) > 1 else None})
        else:
            sts = self._get_client("sts")
            try:
                identity = sts.get_caller_identity()
                accounts.append({"account_id": identity["Account"], "role_name": None})
            except (ClientError, NoCredentialsError) as e:
                logger.warning(f"Could not get AWS identity: {e}")
        return accounts

    async def list_resources(
        self, account_id: str, region: str, resource_types: list[ResourceType] | None = None
    ) -> list[dict[str, Any]]:
        cache_key = key_aws_resource(account_id, region, "all")
        cached = await cache_get(cache_key)
        if cached:
            return cached[:settings.aws_max_resources_per_type]
        async with self.rate_limiter:
            resources = await asyncio.to_thread(self._sync_list_resources, account_id, region)
        await cache_set(cache_key, resources, ttl=ttl_for_resource("mutable"))
        return resources[:settings.aws_max_resources_per_type]

    def _sync_list_resources(self, account_id: str, region: str) -> list[dict[str, Any]]:
        resources = []
        try:
            ec2 = self._get_client("ec2", account_id, region)
            for vpc in ec2.describe_vpcs().get("Vpcs", []):
                resources.append(self._make_resource(vpc, "vpc", account_id, region))
            for subnet in ec2.describe_subnets().get("Subnets", []):
                resources.append(self._make_resource(subnet, "subnet", account_id, region))
            for sg in ec2.describe_security_groups().get("SecurityGroups", []):
                resources.append(self._make_resource(sg, "security_group", account_id, region))
            for rt in ec2.describe_route_tables().get("RouteTables", []):
                resources.append(self._make_resource(rt, "route_table", account_id, region))
            for igw in ec2.describe_internet_gateways().get("InternetGateways", []):
                resources.append(self._make_resource(igw, "internet_gateway", account_id, region))
            for nat in ec2.describe_nat_gateways().get("NatGateways", []):
                resources.append(self._make_resource(nat, "nat_gateway", account_id, region))
        except ClientError as e:
            logger.warning(f"EC2 list failed in {account_id}/{region}: {e}")
        try:
            iam = self._get_client("iam", account_id, "us-east-1")
            for role in iam.list_roles().get("Roles", []):
                resources.append(self._make_resource(role, "iam_role", account_id, "global"))
            for policy in iam.list_policies(Scope="Local").get("Policies", []):
                resources.append(self._make_resource(policy, "iam_policy", account_id, "global"))
        except ClientError as e:
            logger.warning(f"IAM list failed in {account_id}: {e}")
        try:
            rds = self._get_client("rds", account_id, region)
            for db in rds.describe_db_instances().get("DBInstances", []):
                resources.append(self._make_resource(db, "rds_instance", account_id, region))
        except ClientError as e:
            logger.warning(f"RDS list failed in {account_id}/{region}: {e}")
        try:
            s3 = self._get_client("s3", account_id, "us-east-1")
            for bucket in s3.list_buckets().get("Buckets", []):
                resources.append(self._make_resource(bucket, "s3_bucket", account_id, "global"))
        except ClientError as e:
            logger.warning(f"S3 list failed in {account_id}: {e}")
        try:
            elbv2 = self._get_client("elbv2", account_id, region)
            for lb in elbv2.describe_load_balancers().get("LoadBalancers", []):
                resources.append(self._make_resource(lb, "load_balancer", account_id, region))
        except ClientError as e:
            logger.warning(f"ELB list failed in {account_id}/{region}: {e}")
        try:
            lam = self._get_client("lambda", account_id, region)
            for fn in lam.list_functions().get("Functions", []):
                resources.append(self._make_resource(fn, "lambda", account_id, region))
        except ClientError as e:
            logger.warning(f"Lambda list failed in {account_id}/{region}: {e}")
        try:
            eks = self._get_client("eks", account_id, region)
            for cluster in eks.list_clusters().get("clusters", []):
                cluster_detail = eks.describe_cluster(name=cluster).get("cluster", {})
                resources.append(self._make_resource(cluster_detail, "eks_cluster", account_id, region))
        except ClientError as e:
            logger.warning(f"EKS list failed in {account_id}/{region}: {e}")
        return resources

    def _make_resource(self, raw: dict, rtype: str, account_id: str, region: str) -> dict[str, Any]:
        name = ""
        tags = raw.get("Tags", [])
        if isinstance(tags, list):
            for t in tags:
                if t.get("Key") == "Name":
                    name = t.get("Value", "")
                    break
        if not name:
            name = raw.get("Name") or raw.get("VpcId") or raw.get("SubnetId") or raw.get("GroupId") or raw.get("DBInstanceArn") or raw.get("LoadBalancerName") or raw.get("FunctionName") or raw.get("ClusterName") or "unknown"
        return {
            "external_id": raw.get("Arn") or raw.get("VpcId") or raw.get("SubnetId") or raw.get("GroupId") or raw.get("DBInstanceArn") or raw.get("LoadBalancerArn") or raw.get("FunctionArn") or raw.get("ClusterArn") or name,
            "type": rtype,
            "name": name,
            "region": region,
            "account_id": account_id,
            "attributes": raw,
            "tags": {t["Key"]: t["Value"] for t in tags if "Key" in t} if isinstance(tags, list) else {},
        }

    async def get_resource(self, external_id: str) -> dict[str, Any] | None:
        return None
