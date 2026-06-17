"""Cloud provider registry and base classes.
Fix 11: Replaced all print() calls with structlog logger.
"""
from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Any, ClassVar

import structlog

from db import CloudProvider, ResourceType

log = structlog.get_logger("providers")
logger = logging.getLogger(__name__)


class BaseProvider(ABC):
    """Abstract base for cloud providers."""

    provider_name: ClassVar[CloudProvider]
    enabled: ClassVar[bool] = False

    def __init__(self):
        from config import settings
        self.rate_limiter = asyncio.Semaphore(
            getattr(settings, f"{self.provider_name.value}_rate_limit_qps", 10)
        )

    @abstractmethod
    async def test_connectivity(self) -> dict[str, Any]: ...

    @abstractmethod
    async def list_accounts(self) -> list[dict[str, str]]: ...

    @abstractmethod
    async def list_resources(
        self, account_id: str, region: str, resource_types: list[ResourceType] | None = None
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def get_resource(self, external_id: str) -> dict[str, Any] | None: ...


class ProviderRegistry:
    _providers: ClassVar[dict[CloudProvider, type[BaseProvider]]] = {}

    @classmethod
    def register(cls, provider: CloudProvider):
        def decorator(klass):
            cls._providers[provider] = klass
            return klass
        return decorator

    @classmethod
    def get(cls, provider: CloudProvider) -> BaseProvider:
        if provider not in cls._providers:
            raise ValueError(f"Provider {provider} not registered")
        return cls._providers[provider]()

    @classmethod
    def all_enabled(cls) -> list[BaseProvider]:
        return [klass() for klass in cls._providers.values() if klass().enabled]


# Import providers to trigger registration
from .aws import AWSProvider  # noqa: E402
from .gcp import GCPProvider  # noqa: E402
from .azure import AzureProvider  # noqa: E402


# =============================================================
# Connectivity Testing (Fix 11: print() → structlog)
# =============================================================

async def test_all_connectivity() -> None:
    """Test all enabled providers. Outputs structured logs."""
    log.info("connectivity_test_started")
    for klass in ProviderRegistry._providers.values():
        provider = klass()
        provider_name = provider.provider_name.value.upper()
        if not provider.enabled:
            log.info("connectivity_test_skipped", provider=provider_name, reason="disabled")
            continue
        log.info("connectivity_test_started", provider=provider_name)
        try:
            result = await provider.test_connectivity()
            status = result.get("status")
            if status == "ok":
                acc_count = result.get("account_count", result.get("project_count", result.get("subscription_count", 0)))
                res_count = result.get("resources_found", 0)
                log.info(
                    "connectivity_test_ok",
                    provider=provider_name,
                    accounts=acc_count,
                    resources=res_count,
                )
            elif status == "error":
                log.error(
                    "connectivity_test_failed",
                    provider=provider_name,
                    error=result.get("error", "unknown"),
                )
            else:
                log.warning("connectivity_test_unknown", provider=provider_name, status=status)
        except Exception as e:
            log.error("connectivity_test_exception", provider=provider_name, error=str(e))


async def test_aws_connectivity() -> None:
    from .aws import AWSProvider
    result = await AWSProvider().test_connectivity()
    log.info("aws_connectivity", status=result.get("status"), accounts=result.get("account_count", 0))


async def test_gcp_connectivity() -> None:
    from .gcp import GCPProvider
    result = await GCPProvider().test_connectivity()
    log.info("gcp_connectivity", status=result.get("status"), projects=result.get("project_count", 0))


async def test_azure_connectivity() -> None:
    from .azure import AzureProvider
    result = await AzureProvider().test_connectivity()
    log.info("azure_connectivity", status=result.get("status"), subscriptions=result.get("subscription_count", 0))
