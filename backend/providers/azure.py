"""Azure provider - live connectivity via azure-mgmt SDK.
Fix 12: Removed unused AzureCliCredential import.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, ClassVar

from azure.identity import ClientSecretCredential, DefaultAzureCredential
from azure.mgmt.resource.subscriptions import SubscriptionClient
from azure.mgmt.resourcegraph import ResourceGraphClient
from tenacity import retry, stop_after_attempt, wait_exponential

from cache import cache_get, cache_set, ttl_for_resource
from config import settings
from db import CloudProvider, ResourceType

from . import BaseProvider, ProviderRegistry

logger = logging.getLogger(__name__)


@ProviderRegistry.register(CloudProvider.AZURE)
class AzureProvider(BaseProvider):
    provider_name: ClassVar[CloudProvider] = CloudProvider.AZURE

    def __init__(self):
        super().__init__()
        self.enabled = settings.azure_enabled
        self._credential = None

    def _get_credential(self):
        if self._credential:
            return self._credential
        try:
            if settings.azure_client_id and settings.azure_client_secret and settings.azure_tenant_id:
                self._credential = ClientSecretCredential(
                    tenant_id=settings.azure_tenant_id,
                    client_id=settings.azure_client_id,
                    client_secret=settings.azure_client_secret,
                )
            else:
                self._credential = DefaultAzureCredential()
        except Exception as e:
            logger.warning(f"Failed to initialize Azure credential: {e}")
        return self._credential

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=10))
    async def test_connectivity(self) -> dict[str, Any]:
        if not self.enabled:
            return {"status": "disabled", "message": "AZURE_ENABLED=false"}
        try:
            subs = await self.list_accounts()
            total = 0
            for sub in subs[:3]:
                for region in ["eastus", "westeurope"]:
                    resources = await self.list_resources(sub["account_id"], region)
                    total += len(resources)
            return {"status": "ok", "subscription_count": len(subs), "resources_found": total}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    async def list_accounts(self) -> list[dict[str, str]]:
        try:
            cred = self._get_credential()
            if not cred:
                return []
            client = SubscriptionClient(cred)
            subs = []
            for sub in client.subscriptions.list():
                subs.append({"account_id": sub.subscription_id, "name": sub.display_name})
            return subs
        except Exception as e:
            logger.error(f"Azure list_subscriptions failed: {e}")
            return []

    async def list_resources(
        self, subscription_id: str, region: str, resource_types: list[ResourceType] | None = None
    ) -> list[dict[str, Any]]:
        from cache import key_azure_resource
        cache_key = key_azure_resource(subscription_id, region, "all")
        cached = await cache_get(cache_key)
        if cached:
            return cached[:settings.azure_max_resources_per_type]
        async with self.rate_limiter:
            resources = await asyncio.to_thread(self._sync_list_resources, subscription_id, region)
        await cache_set(cache_key, resources, ttl=ttl_for_resource("mutable"))
        return resources[:settings.azure_max_resources_per_type]

    def _sync_list_resources(self, subscription_id: str, region: str) -> list[dict[str, Any]]:
        try:
            cred = self._get_credential()
            if not cred:
                return []
            client = ResourceGraphClient(cred)
            query = f"""
            Resources
            | where location == '{region}' or isempty(location)
            | project id, name, type, location, subscriptionId, resourceGroup, properties, tags
            | limit {settings.azure_max_resources_per_type}
            """
            result = client.resources(query=query, subscriptions=[subscription_id])
            type_map = {
                "microsoft.network/virtualnetworks": "virtual_network",
                "microsoft.network/networksecuritygroups": "network_security_group",
                "microsoft.network/applicationsecuritygroups": "security_group",
                "microsoft.compute/virtualmachines": "vm",
                "microsoft.sql/servers/databases": "sql_database",
                "microsoft.storage/storageaccounts": "storage_account",
                "microsoft.managedidentity/userassignedidentities": "managed_identity",
                "microsoft.network/loadbalancers": "load_balancer",
                "microsoft.web/sites": "function_app",
                "microsoft.containerService/managedClusters": "aks_cluster",
                "microsoft.network/virtualnetworks/subnets": "subnet",
            }
            resources = []
            for row in result.data:
                raw_type = (row.get("type") or "").lower()
                rtype = type_map.get(raw_type, "other")
                resources.append({
                    "external_id": row["id"],
                    "type": rtype,
                    "name": row.get("name", ""),
                    "region": row.get("location"),
                    "account_id": subscription_id,
                    "attributes": row.get("properties", {}),
                    "tags": row.get("tags", {}),
                })
            return resources
        except Exception as e:
            logger.error(f"Azure ResourceGraph query failed: {e}")
            return []

    async def get_resource(self, external_id: str) -> dict[str, Any] | None:
        return None
