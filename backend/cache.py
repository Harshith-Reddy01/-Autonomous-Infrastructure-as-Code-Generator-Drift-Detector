"""Redis cache helpers."""
from __future__ import annotations

import json
from typing import Any

import redis.asyncio as redis

from config import settings

_redis_pool: redis.ConnectionPool | None = None


def get_redis() -> redis.Redis:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = redis.ConnectionPool.from_url(
            settings.redis_url, max_connections=50, decode_responses=True,
        )
    return redis.Redis(connection_pool=_redis_pool)


async def cache_get(key: str) -> Any | None:
    try:
        r = get_redis()
        value = await r.get(key)
        if value is None:
            return None
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
    except Exception:
        return None


async def cache_set(key: str, value: Any, ttl: int | None = None) -> None:
    try:
        r = get_redis()
        serialized = value if isinstance(value, (str, bytes)) else json.dumps(value, default=str)
        await r.set(key, serialized, ex=ttl)
    except Exception:
        pass


async def cache_delete(key: str) -> None:
    try:
        r = get_redis()
        await r.delete(key)
    except Exception:
        pass


async def cache_delete_pattern(pattern: str) -> int:
    try:
        r = get_redis()
        count = 0
        async for key in r.scan_iter(match=pattern, count=100):
            await r.delete(key)
            count += 1
        return count
    except Exception:
        return 0


def key_aws_resource(account_id: str, region: str, resource_type: str) -> str:
    return f"aws:{account_id}:{region}:{resource_type}"


def key_gcp_resource(project: str, region: str, resource_type: str) -> str:
    return f"gcp:{project}:{region}:{resource_type}"


def key_azure_resource(sub_id: str, region: str, resource_type: str) -> str:
    return f"azure:{sub_id}:{region}:{resource_type}"


def key_terraform_plan(plan_hash: str) -> str:
    return f"tf:plan:{plan_hash}"


def key_gnn_embedding(graph_hash: str) -> str:
    return f"gnn:embed:{graph_hash}"


def key_cost_estimate(resource_id: str) -> str:
    return f"cost:{resource_id}"


def ttl_for_resource(resource_type: str) -> int:
    static_types = {"region", "availability_zone", "instance_type", "pricing"}
    return settings.redis_cache_ttl_static if resource_type in static_types else settings.redis_cache_ttl_mutable
