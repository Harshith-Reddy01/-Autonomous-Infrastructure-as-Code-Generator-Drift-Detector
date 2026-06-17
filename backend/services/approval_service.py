"""Approval workflow service."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db import ApprovalComment, ApprovalRequest, ApprovalStatus, BlastRadiusResult, CostEstimate

logger = logging.getLogger(__name__)


async def create_approval(
    db: AsyncSession,
    plan_id: str,
    title: str,
    description: str | None,
    plan_data: dict[str, Any],
    requested_by: str,
    blast_radius_id: UUID | None = None,
    cost_estimate_id: UUID | None = None,
    llm_summary: str | None = None,
) -> ApprovalRequest:
    approval = ApprovalRequest(
        plan_id=plan_id,
        title=title,
        description=description,
        plan_data=plan_data,
        status=ApprovalStatus.PENDING,
        requested_by=requested_by,
        blast_radius_id=blast_radius_id,
        cost_estimate_id=cost_estimate_id,
        llm_summary=llm_summary,
    )
    db.add(approval)
    await db.commit()
    await db.refresh(approval)
    return approval


async def review_approval(
    db: AsyncSession,
    approval_id: UUID,
    decision: str,
    reviewer: str,
    comments: str | None = None,
) -> ApprovalRequest:
    approval = (await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == approval_id))).scalar_one_or_none()
    if not approval:
        raise ValueError(f"Approval {approval_id} not found")
    approval.status = ApprovalStatus(decision)
    approval.reviewed_by = reviewer
    approval.review_comments = comments
    approval.decision_at = datetime.utcnow()
    await db.commit()
    await db.refresh(approval)
    return approval


async def add_comment(
    db: AsyncSession,
    approval_id: UUID,
    user: str,
    comment: str,
) -> ApprovalComment:
    c = ApprovalComment(approval_id=approval_id, user=user, comment=comment)
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return c


async def get_approval_with_context(
    db: AsyncSession,
    approval_id: UUID,
) -> dict[str, Any]:
    approval = (await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == approval_id))).scalar_one_or_none()
    if not approval:
        raise ValueError("not found")
    comments = (await db.execute(select(ApprovalComment).where(ApprovalComment.approval_id == approval_id).order_by(ApprovalComment.created_at))).scalars().all()
    blast_radius = None
    cost_estimate = None
    if approval.blast_radius_id:
        br = (await db.execute(select(BlastRadiusResult).where(BlastRadiusResult.id == approval.blast_radius_id))).scalar_one_or_none()
        if br:
            blast_radius = {
                "graph_size": br.graph_size,
                "affected_count": len(br.affected_resources or []),
                "confidence": br.confidence,
                "summary": br.summary,
            }
    if approval.cost_estimate_id:
        ce = (await db.execute(select(CostEstimate).where(CostEstimate.id == approval.cost_estimate_id))).scalar_one_or_none()
        if ce:
            cost_estimate = {
                "current_monthly": ce.current_monthly,
                "projected_monthly": ce.projected_monthly,
                "monthly_delta": ce.monthly_delta,
                "currency": ce.currency,
            }
    return {
        "id": str(approval.id),
        "plan_id": approval.plan_id,
        "title": approval.title,
        "description": approval.description,
        "status": approval.status.value if hasattr(approval.status, 'value') else str(approval.status),
        "requested_by": approval.requested_by,
        "reviewed_by": approval.reviewed_by,
        "review_comments": approval.review_comments,
        "decision_at": approval.decision_at.isoformat() if approval.decision_at else None,
        "created_at": approval.created_at.isoformat(),
        "updated_at": approval.updated_at.isoformat(),
        "llm_summary": approval.llm_summary,
        "blast_radius": blast_radius,
        "cost_estimate": cost_estimate,
        "comments": [
            {"id": str(c.id), "user": c.user, "comment": c.comment, "created_at": c.created_at.isoformat()}
            for c in comments
        ],
    }
