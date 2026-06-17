"""End-to-end tests with LocalStack."""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("AWS_ENDPOINT_URL", "http://localhost:4566")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")

import pytest
from httpx import AsyncClient

from auth import hash_password
from db import AsyncSessionLocal, CloudAccount, CloudProvider, User
from main import app
from providers.aws import AWSProvider


@pytest.fixture
async def db_session():
    async with AsyncSessionLocal() as session:
        yield session


@pytest.fixture
async def client():
    async with AsyncClient(app=app, base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def test_user(db_session):
    user = User(username="test_admin", email="t@t.local", hashed_password=hash_password("test"), role="admin", is_active=True)
    db_session.add(user)
    await db_session.commit()
    yield user
    await db_session.delete(user)
    await db_session.commit()


@pytest.fixture
async def auth_headers(client, test_user):
    r = await client.post("/api/v1/auth/login", params={"username": "test_admin", "password": "test"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.asyncio
async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_login_default(client):
    r = await client.post("/api/v1/auth/login", params={"username": "admin", "password": "admin"})
    assert r.status_code == 200
    assert "access_token" in r.json()


@pytest.mark.asyncio
async def test_protected_endpoint(client):
    r = await client.get("/api/v1/infrastructure/cloud-accounts")
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_aws_provider_localstack():
    provider = AWSProvider()
    result = await provider.test_connectivity()
    assert result["status"] == "ok"
    assert result["is_localstack"] is True


@pytest.mark.asyncio
async def test_topology(client, auth_headers):
    r = await client.get("/api/v1/infrastructure/topology", headers=auth_headers)
    assert r.status_code == 200
    data = r.json()
    assert "nodes" in data and "edges" in data


@pytest.mark.asyncio
async def test_blast_radius(client, auth_headers):
    plan = {"plan_id": "test", "resource_changes": [{"address": "aws_vpc.main", "type": "aws_vpc", "change": {"actions": ["update"]}}]}
    r = await client.post("/api/v1/analysis/blast-radius", json={"plan_json": plan, "include_cost": False, "include_compliance": False}, headers=auth_headers)
    assert r.status_code == 200
    data = r.json()
    assert "affected_resources" in data
    assert "confidence" in data


@pytest.mark.asyncio
async def test_cost_summary(client, auth_headers):
    r = await client.get("/api/v1/analysis/cost/summary", headers=auth_headers)
    assert r.status_code == 200
    data = r.json()
    assert "current_monthly" in data
    assert "by_provider" in data


@pytest.mark.asyncio
async def test_approval_workflow(client, auth_headers):
    r = await client.post("/api/v1/analysis/approvals", json={"plan_id": "p1", "title": "T", "plan_data": {}}, headers=auth_headers)
    assert r.status_code == 201
    aid = r.json()["id"]
    r2 = await client.post(f"/api/v1/analysis/approvals/{aid}/review", json={"status": "approved", "comments": "ok"}, headers=auth_headers)
    assert r2.status_code == 200
    assert r2.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_nl_to_iac(client, auth_headers):
    r = await client.post("/api/v1/nl-to-iac", json={"description": "Create a VPC with 2 subnets and a database", "provider": "aws"}, headers=auth_headers)
    assert r.status_code == 200
    data = r.json()
    assert "terraform_hcl" in data
    assert "pulumi_typescript" in data
    assert "validation_report" in data


@pytest.mark.asyncio
async def test_policy_test(client, auth_headers):
    r = await client.post("/api/v1/policies/test", json={"rego_content": "package test\ndeny[msg] { true; msg := \"test violation\" }", "input_data": {"resources": []}}, headers=auth_headers)
    assert r.status_code == 200


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
