"""GCP provider - live connectivity via google-cloud SDK."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, ClassVar

from google.cloud import asset_v1
from google.cloud import resourcemanager_v3 as resourcemanager_v1
from google.oauth2 import service_account
from tenacity import retry, stop_after_attempt, wait_exponential

from cache import cache_get, cache_set, ttl_for_resource
from config import settings
from db import CloudProvider, ResourceType

from . import BaseProvider, ProviderRegistry

logger = logging.getLogger(__name__)


@ProviderRegistry.register(CloudProvider.GCP)
class GCPProvider(BaseProvider):
    provider_name: ClassVar[CloudProvider] = CloudProvider.GCP

    def __init__(self):
        super().__init__()
        self.enabled = settings.gcp_enabled
        self._credentials = None

    def _get_credentials(self):
        if self._credentials:
            return self._credentials
        sa_path = settings.gcp_sa_key_path or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        if sa_path and os.path.exists(sa_path):
            try:
                self._credentials = service_account.Credentials.from_service_account_file(
                    sa_path, scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
            except Exception as e:
                logger.warning(f"Failed to load GCP SA key: {e}")
        return self._credentials

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=10))
    async def test_connectivity(self) -> dict[str, Any]:
        if not self.enabled:
            return {"status": "disabled", "message": "GCP_ENABLED=false"}
        try:
            projects = await self.list_accounts()
            total = 0
            for project in projects[:3]:
                for region in ["us-central1", "us-east1"]:
                    resources = await self.list_resources(project["account_id"], region)
                    total += len(resources)
            return {"status": "ok", "project_count": len(projects), "resources_found": total}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    async def list_accounts(self) -> list[dict[str, str]]:
        try:
            client = resourcemanager_v1.ProjectsClient(credentials=self._get_credentials())
            projects = []
            for project in client.search_projects():
                projects.append({"account_id": project.project_id, "name": project.display_name})
            return projects
        except Exception as e:
            logger.error(f"GCP list_projects failed: {e}")
            return []

    async def list_resources(
        self, project: str, region: str, resource_types: list[ResourceType] | None = None
    ) -> list[dict[str, Any]]:
        from cache import key_gcp_resource
        cache_key = key_gcp_resource(project, region, "all")
        cached = await cache_get(cache_key)
        if cached:
            return cached[:settings.gcp_max_resources_per_type]
        async with self.rate_limiter:
            resources = await asyncio.to_thread(self._sync_list_resources, project, region)
        await cache_set(cache_key, resources, ttl=ttl_for_resource("mutable"))
        return resources[:settings.gcp_max_resources_per_type]

    def _sync_list_resources(self, project: str, region: str) -> list[dict[str, Any]]:
        creds = self._get_credentials()
        if not creds:
            logger.warning(f"No GCP credentials available for {project}")
            return []
        try:
            client = asset_v1.AssetServiceClient(credentials=creds)
            request = asset_v1.ListAssetsRequest(
                parent=f"projects/{project}",
                asset_types=[
                    "compute.googleapis.com/Instance",
                    "compute.googleapis.com/Network",
                    "compute.googleapis.com/Subnetwork",
                    "compute.googleapis.com/Firewall",
                    "iam.googleapis.com/ServiceAccount",
                    "storage.googleapis.com/Bucket",
                    "container.googleapis.com/Cluster",
                    "sqladmin.googleapis.com/Instance",
                    "cloudfunctions.googleapis.com/CloudFunction",
                ],
            )
            resources = []
            for asset in client.list_assets(request=request):
                rtype_raw = asset.asset_type.split("/")[-1].lower()
                type_map = {
                    "instance": "compute_instance",
                    "network": "vpc",
                    "subnetwork": "subnet",
                    "firewall": "firewall",
                    "serviceaccount": "service_account",
                    "bucket": "storage_bucket",
                    "cluster": "gke_cluster",
                    "sqlinstance": "sql_instance",
                    "cloudfunction": "cloud_function",
                }
                rtype = type_map.get(rtype_raw, rtype_raw)
                data = dict(asset.resource.data) if asset.resource and asset.resource.data else {}
                resources.append({
                    "external_id": asset.name,
                    "type": rtype,
                    "name": data.get("name", asset.name.split("/")[-1]),
                    "region": data.get("region", region),
                    "account_id": project,
                    "attributes": data,
                    "tags": data.get("labels", {}),
                })
            return resources
        except Exception as e:
            logger.error(f"GCP list_assets failed for {project}: {e}")
            return []

    async def get_resource(self, external_id: str) -> dict[str, Any] | None:
        return None
