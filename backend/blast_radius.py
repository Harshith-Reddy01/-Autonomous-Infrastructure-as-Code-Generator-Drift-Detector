"""Blast radius prediction - calls GNN service or falls back to graph traversal."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
import networkx as nx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cache import cache_get, cache_set
from config import settings
from db import BlastRadiusResult, Relationship, Resource
from services.cost_estimator import estimate_cost

logger = logging.getLogger(__name__)


async def predict_blast_radius(db: AsyncSession, plan_input: str | dict, include_cost: bool = True, include_compliance: bool = False) -> dict[str, Any]:
    plan = plan_input if isinstance(plan_input, dict) else _try_parse(plan_input)
    plan_id = plan.get("plan_id", str(uuid4()))
    plan_hash = hashlib.sha256(json.dumps(plan, sort_keys=True, default=str).encode()).hexdigest()[:16]
    cache_key = f"blast:{plan_hash}"
    cached = await cache_get(cache_key)
    if cached:
        return cached
    graph = await _build_infra_graph(db)
    changes = _extract_changes(plan)
    changed_ids = [c["resource_id"] for c in changes if "resource_id" in c]
    if not changed_ids:
        affected = await _call_gnn(graph, plan)
    else:
        affected = await _graph_analysis(db, graph, changed_ids)
    cost_impact = None
    if include_cost:
        try:
            cost_result = await estimate_cost(db, plan)
            cost_impact = {
                "current_monthly": cost_result.get("current_monthly", 0.0),
                "projected_monthly": cost_result.get("projected_monthly", 0.0),
                "monthly_delta": cost_result.get("monthly_delta", 0.0),
                "breakdown": cost_result.get("breakdown", {}),
                "currency": cost_result.get("currency", "USD"),
            }
        except Exception as e:
            logger.warning(f"Cost analysis failed: {e}")
    summary = None
    try:
        from llm import generate_summary
        llm_result = await generate_summary(json.dumps(plan, default=str), context="general")
        summary = llm_result.get("summary")
    except Exception as e:
        logger.warning(f"LLM summary failed: {e}")
    confidence = _calculate_confidence(affected, graph.number_of_nodes())
    try:
        from main import GNN_CONFIDENCE
        GNN_CONFIDENCE.observe(confidence)
    except Exception:
        pass  # Histogram may not be available in tests
    result = {
        "plan_id": plan_id, "affected_resources": affected, "graph_size": graph.number_of_nodes(),
        "model_version": "gnn_v1", "confidence": confidence, "summary": summary,
        "cost_impact": cost_impact, "compliance_impact": None, "created_at": datetime.utcnow().isoformat(),
    }
    record = BlastRadiusResult(
        plan_id=plan_id, affected_resources=affected, graph_size=graph.number_of_nodes(),
        model_version="gnn_v1", confidence=confidence, summary=summary, cost_impact=cost_impact,
    )
    db.add(record)
    await db.commit()
    await cache_set(cache_key, result, ttl=3600)
    return result


async def _build_infra_graph(db: AsyncSession) -> nx.DiGraph:
    graph = nx.DiGraph()
    resources = (await db.execute(select(Resource).limit(5000))).scalars().all()
    for r in resources:
        rtype = r.resource_type.value if hasattr(r.resource_type, 'value') else str(r.resource_type)
        graph.add_node(r.external_id, resource_type=rtype, name=r.name, region=r.region or "")
    rels = (await db.execute(select(Relationship).limit(20000))).scalars().all()
    ext_to_id = {r.id: r.external_id for r in resources}
    for rel in rels:
        src = ext_to_id.get(rel.source_id)
        tgt = ext_to_id.get(rel.target_id)
        if src and tgt:
            graph.add_edge(src, tgt, relationship=rel.relationship_type)
    return graph


def _extract_changes(plan: dict) -> list[dict]:
    changes = []
    for change in plan.get("resource_changes", []):
        addr = change.get("address", "")
        actions = change.get("change", {}).get("actions", [])
        changes.append({"resource_id": addr, "actions": actions, "type": change.get("type", "")})
    return changes


async def _call_gnn(graph: nx.DiGraph, plan: dict) -> list[dict]:
    try:
        changes = _extract_changes(plan)
        changed_resource_id = next(
            (c["resource_id"] for c in changes if c.get("resource_id") and c["resource_id"] in graph),
            None,
        )
        nodes_payload = [
            {"id": n, "type": data.get("resource_type", "other"), "provider": data.get("provider", "aws"),
             "region": data.get("region"), "attributes": data.get("attributes", {}),
             "monthly_cost": data.get("monthly_cost"), "drift_frequency": data.get("drift_frequency", 0.0),
             "compliance_score": data.get("compliance_score", 100.0), "label": data.get("name", n)}
            for n, data in graph.nodes(data=True)
        ]
        edges_payload = [
            {"source": u, "target": v, "edge_type": graph.edges[u, v].get("relationship", "explicit")}
            for u, v in graph.edges()
        ]
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{settings.gnn_inference_url}/predict",
                json={"nodes": nodes_payload, "edges": edges_payload,
                      "changed_resource_id": changed_resource_id, "threshold": 0.3},
            )
            if response.status_code == 200:
                return response.json().get("affected_resources", [])
            logger.warning(f"GNN service returned {response.status_code}: {response.text[:300]}")
    except Exception as e:
        logger.warning(f"GNN service unavailable: {e}")
    return _fallback_graph(graph, plan)


async def _graph_analysis(db: AsyncSession, graph: nx.DiGraph, changed_ids: list[str]) -> list[dict]:
    affected = []
    for changed_id in changed_ids:
        if changed_id not in graph:
            continue
        distances = nx.single_source_shortest_path_length(graph, changed_id, cutoff=10)
        for resource_id, distance in distances.items():
            if resource_id == changed_id:
                continue
            node_data = graph.nodes[resource_id]
            rtype = node_data.get("resource_type", "other")
            base_prob = max(0.1, 0.95 ** distance)
            sensitivity = {
                "rds_instance": 1.5, "sql_instance": 1.5, "sql_database": 1.5,
                "eks_cluster": 1.4, "gke_cluster": 1.4, "aks_cluster": 1.4,
                "ec2_instance": 1.2, "compute_instance": 1.2, "vm": 1.2,
                "load_balancer": 1.1, "lambda": 1.3, "cloud_function": 1.3,
                "iam_role": 1.0, "service_account": 1.0, "managed_identity": 1.0,
                "vpc": 0.9, "subnet": 1.0, "security_group": 1.3, "firewall": 1.3, "network_security_group": 1.3,
            }.get(rtype, 1.0)
            probability = min(1.0, base_prob * sensitivity)
            affected.append({
                "resource_id": resource_id, "resource_name": node_data.get("name", resource_id),
                "resource_type": rtype, "disruption_probability": round(probability, 3),
                "severity": _classify_severity(probability), "distance": distance, "direct_impact": distance == 1,
            })
    affected.sort(key=lambda x: x["disruption_probability"], reverse=True)
    return affected[:100]


def _fallback_graph(graph: nx.DiGraph, plan: dict) -> list[dict]:
    affected = []
    for change in plan.get("resource_changes", []):
        addr = change.get("address", "")
        if addr in graph:
            distances = nx.single_source_shortest_path_length(graph, addr, cutoff=5)
            for rid, dist in distances.items():
                if rid == addr:
                    continue
                node_data = graph.nodes[rid]
                prob = max(0.1, 0.8 ** dist)
                affected.append({
                    "resource_id": rid, "resource_name": node_data.get("name", rid),
                    "resource_type": node_data.get("resource_type", "other"),
                    "disruption_probability": prob, "severity": _classify_severity(prob),
                    "distance": dist, "direct_impact": dist == 1,
                })
    return sorted(affected, key=lambda x: x["disruption_probability"], reverse=True)[:50]


def _classify_severity(prob: float) -> str:
    if prob > 0.7: return "critical"
    if prob > 0.5: return "high"
    if prob > 0.3: return "medium"
    return "low"


def _calculate_confidence(affected: list, graph_size: int) -> float:
    if not affected:
        return 0.0
    base = min(1.0, len(affected) / 50)
    size_penalty = max(0.0, 1.0 - (graph_size / 10000))
    return round((base * 0.7 + size_penalty * 0.3), 3)


def _try_parse(text: str) -> dict:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {"raw": text}
