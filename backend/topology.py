"""Topology graph builder for Cytoscape visualization."""
from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db import ComplianceFinding, ComplianceStatus, DriftEvent, DriftSeverity, Relationship, Resource


async def build_topology(db: AsyncSession, cloud_account_id: UUID | None = None, max_nodes: int = 5000) -> dict[str, Any]:
    query = select(Resource).limit(max_nodes)
    if cloud_account_id:
        query = query.where(Resource.cloud_account_id == cloud_account_id)
    query = query.order_by(Resource.created_at.desc())
    resources = (await db.execute(query)).scalars().all()
    if not resources:
        return {"nodes": [], "edges": [], "summary": {"total_resources": 0, "total_relationships": 0, "providers": {}}}
    res_ids = [r.id for r in resources]
    rel_q = select(Relationship).where(Relationship.source_id.in_(res_ids), Relationship.target_id.in_(res_ids))
    relationships = (await db.execute(rel_q)).scalars().all()
    drift_map = await _get_drift_status_map(db, res_ids)
    violation_map = await _get_violation_map(db, res_ids)
    nodes = []
    for r in resources:
        ext_id = r.external_id
        nodes.append({
            "id": ext_id, "label": r.name,
            "type": r.resource_type.value if hasattr(r.resource_type, 'value') else str(r.resource_type),
            "provider": r.provider.value if hasattr(r.provider, 'value') else str(r.provider),
            "drift_status": drift_map.get(r.id, "in_sync"),
            "compliance_violations": violation_map.get(r.id, 0),
            "monthly_cost": r.monthly_cost,
        })
    ext_to_id = {r.external_id: r.id for r in resources}
    edges = []
    for rel in relationships:
        src = ext_to_id.get(rel.source_id)
        tgt = ext_to_id.get(rel.target_id)
        if src and tgt:
            src_ext = next((r.external_id for r in resources if r.id == rel.source_id), None)
            tgt_ext = next((r.external_id for r in resources if r.id == rel.target_id), None)
            if src_ext and tgt_ext:
                et = "explicit"
                if rel.edge_features and isinstance(rel.edge_features, dict):
                    et = rel.edge_features.get("type", "explicit")
                edges.append({"source": src_ext, "target": tgt_ext, "relationship": rel.relationship_type, "edge_type": et})
    by_provider: dict[str, int] = {}
    total_cost = 0.0
    for r in resources:
        prov = r.provider.value if hasattr(r.provider, 'value') else str(r.provider)
        by_provider[prov] = by_provider.get(prov, 0) + 1
        if r.monthly_cost:
            total_cost += r.monthly_cost
    summary = {
        "total_resources": len(resources),
        "total_relationships": len(edges),
        "providers": by_provider,
        "total_monthly_cost": round(total_cost, 2),
        "drift_count": sum(1 for s in drift_map.values() if s != "in_sync"),
        "violation_count": sum(violation_map.values()),
    }
    return {"nodes": nodes, "edges": edges, "summary": summary}


async def extract_relationships(db: AsyncSession, resource_id: UUID, raw_attributes: dict) -> list[dict]:
    relationships = []
    patterns = {
        r'vpc-\w+': 'contains_vpc', r'subnet-\w+': 'uses_subnet', r'sg-\w+': 'references_security_group',
        r'arn:aws:iam::\d+:role/[\w-]+': 'uses_iam_role', r'arn:aws:rds:[\w-]+:\d+:db:[\w-]+': 'uses_rds',
    }
    attr_text = str(raw_attributes)
    for pattern, rel_type in patterns.items():
        for match in re.finditer(pattern, attr_text):
            ref = match.group(0)
            target_q = select(Resource).where(Resource.external_id.contains(ref))
            target = (await db.execute(target_q)).scalar_one_or_none()
            if target and target.id != resource_id:
                relationships.append({
                    "source_id": resource_id, "target_id": target.id,
                    "relationship_type": rel_type,
                    "edge_features": {"type": "implicit", "pattern": pattern},
                })
    return relationships


async def _get_drift_status_map(db: AsyncSession, resource_ids: list[UUID]) -> dict[UUID, str]:
    if not resource_ids:
        return {}
    subq = (
        select(DriftEvent.resource_id, func.max(DriftEvent.detected_at).label("max_detected"))
        .where(DriftEvent.resource_id.in_(resource_ids))
        .group_by(DriftEvent.resource_id)
        .subquery()
    )
    query = select(DriftEvent).join(
        subq, (DriftEvent.resource_id == subq.c.resource_id) & (DriftEvent.detected_at == subq.c.max_detected)
    )
    events = (await db.execute(query)).scalars().all()
    severity_map = {DriftSeverity.COSMETIC: "cosmetic", DriftSeverity.FUNCTIONAL: "functional", DriftSeverity.SECURITY: "security", DriftSeverity.CRITICAL: "critical", DriftSeverity.HIGH: "high", DriftSeverity.MEDIUM: "medium", DriftSeverity.LOW: "low"}
    return {e.resource_id: severity_map.get(e.severity, "in_sync") for e in events}


async def _get_violation_map(db: AsyncSession, resource_ids: list[UUID]) -> dict[UUID, int]:
    if not resource_ids:
        return {}
    query = (
        select(ComplianceFinding.resource_id, func.count(ComplianceFinding.id).label("count"))
        .where(ComplianceFinding.resource_id.in_(resource_ids), ComplianceFinding.status == "FAIL")
        .group_by(ComplianceFinding.resource_id)
    )
    return {row.resource_id: row.count for row in (await db.execute(query)).all()}
