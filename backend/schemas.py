"""Pydantic request/response models."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr


class BaseSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


# Auth
class UserCreate(BaseSchema):
    username: str
    email: EmailStr
    password: str
    role: Literal["admin", "operator", "viewer", "auditor"] = "viewer"


class UserResponse(BaseSchema):
    id: uuid.UUID
    username: str
    email: str
    role: str
    is_active: bool
    created_at: datetime
    last_login: datetime | None


class TokenResponse(BaseSchema):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


# Cloud Accounts
class CloudAccountCreate(BaseSchema):
    provider: str
    account_id: str
    alias: str | None = None
    role_arn: str | None = None
    external_id: str | None = None
    regions: list[str] = []


class CloudAccountResponse(BaseSchema):
    id: uuid.UUID
    provider: str
    account_id: str
    alias: str | None
    regions: list[str]
    is_active: bool
    last_scan_at: datetime | None
    created_at: datetime


# Scans
class ScanCreate(BaseSchema):
    cloud_account_id: uuid.UUID
    scan_type: Literal["full", "incremental"] = "full"
    regions: list[str] | None = None


class ScanResponse(BaseSchema):
    id: uuid.UUID
    cloud_account_id: uuid.UUID
    provider: str
    status: str
    scan_type: str
    regions: list[str]
    resource_count: int
    started_at: datetime | None
    completed_at: datetime | None
    error_message: str | None
    created_at: datetime
    initiator: str | None


class ScanTriggerRequest(BaseSchema):
    provider: str
    account_ids: list[str] | None = None
    regions: list[str] | None = None
    scan_type: Literal["full", "incremental"] = "full"


# Resources
class ResourceResponse(BaseSchema):
    id: uuid.UUID
    scan_id: uuid.UUID
    cloud_account_id: uuid.UUID
    provider: str
    resource_type: str
    external_id: str
    name: str
    region: str | None
    attributes: dict[str, Any]
    tags: dict[str, str]
    monthly_cost: float | None
    created_at: datetime


# Topology
class TopologyNode(BaseSchema):
    id: str
    label: str
    type: str
    provider: str
    drift_status: Literal["in_sync", "cosmetic", "functional", "security"] = "in_sync"
    compliance_violations: int = 0
    monthly_cost: float | None = None


class TopologyEdge(BaseSchema):
    source: str
    target: str
    relationship: str
    edge_type: Literal["explicit", "implicit", "sg_ref", "data_source"] = "explicit"


class TopologyResponse(BaseSchema):
    nodes: list[TopologyNode]
    edges: list[TopologyEdge]
    summary: dict[str, Any]


# Drift
class DriftEventResponse(BaseSchema):
    id: uuid.UUID
    resource_id: uuid.UUID
    scan_id: uuid.UUID
    severity: str
    attribute_name: str
    declared_value: Any
    actual_value: Any
    semantic_equivalent: bool
    cascade_affected: list[str]
    root_cause: str | None
    detected_at: datetime
    remediated: bool


class DriftSummaryResponse(BaseSchema):
    total_events: int
    by_severity: dict[str, int]
    by_provider: dict[str, int]
    recent_events: list[DriftEventResponse]


class RemediationPlanRequest(BaseSchema):
    drift_event_ids: list[uuid.UUID]
    action: Literal["restore_state", "adopt_drifted_state"] = "restore_state"


class RemediationPlanResponse(BaseSchema):
    plan_id: str
    terraform_plan: str
    explanation: str
    estimated_impact: dict[str, Any]


# Compliance
class ComplianceFindingResponse(BaseSchema):
    id: uuid.UUID
    control_id: str
    control_title: str
    severity: str
    status: str
    evidence: dict[str, Any]
    remediation_guidance: str | None
    created_at: datetime


class ComplianceScanResponse(BaseSchema):
    id: uuid.UUID
    cloud_account_id: uuid.UUID
    provider: str
    framework: str
    status: str
    pass_count: int
    fail_count: int
    manual_count: int
    score: float
    started_at: datetime | None
    completed_at: datetime | None


class ComplianceSummaryResponse(BaseSchema):
    overall_score: float
    by_provider: dict[str, float]
    by_framework: dict[str, float]
    trend: list[dict[str, Any]]
    critical_findings: list[ComplianceFindingResponse]


# Policies
class PolicyCreate(BaseSchema):
    name: str
    description: str | None = None
    provider: str | None = None
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    rego_content: str


class PolicyUpdate(BaseSchema):
    description: str | None = None
    severity: str | None = None
    rego_content: str | None = None
    enabled: bool | None = None


class PolicyResponse(BaseSchema):
    id: uuid.UUID
    name: str
    description: str | None
    provider: str | None
    severity: str
    enabled: bool
    version: int
    author: str | None
    rego_content: str
    created_at: datetime
    updated_at: datetime


class PolicyViolationResponse(BaseSchema):
    policy_name: str
    resource_id: str
    message: str
    severity: str
    detected_at: datetime


class PolicyTestRequest(BaseSchema):
    rego_content: str
    input_data: dict[str, Any]


class PolicyTestResponse(BaseSchema):
    violations: list[str]
    valid: bool
    errors: list[str] = []


# Blast Radius
class BlastRadiusRequest(BaseSchema):
    plan_json: dict[str, Any] | str
    include_cost: bool = True
    include_compliance: bool = True


class AffectedResource(BaseSchema):
    resource_id: str
    resource_name: str
    resource_type: str
    disruption_probability: float
    severity: Literal["low", "medium", "high", "critical"]
    distance: int
    direct_impact: bool


class BlastRadiusResponse(BaseSchema):
    plan_id: str
    affected_resources: list[AffectedResource]
    graph_size: int
    model_version: str
    confidence: float
    summary: str | None
    cost_impact: dict[str, Any] | None
    compliance_impact: dict[str, Any] | None
    created_at: datetime


# Cost
class CostEstimateRequest(BaseSchema):
    plan_json: dict[str, Any] | str | None = None
    resource_id: uuid.UUID | None = None


class CostEstimateResponse(BaseSchema):
    id: uuid.UUID
    current_monthly: float
    projected_monthly: float
    monthly_delta: float
    breakdown: dict[str, float]
    currency: str
    source: str
    created_at: datetime


class CostSummaryResponse(BaseSchema):
    current_monthly: float
    projected_monthly: float
    delta: float
    by_provider: dict[str, float]
    by_service: dict[str, float]
    trend: list[dict[str, Any]]


# LLM
class LLMSummaryRequest(BaseSchema):
    plan_json: dict[str, Any] | str
    context: Literal["approval", "drift", "compliance", "general"] = "general"


class LLMSummaryResponse(BaseSchema):
    summary: str
    risk_assessment: str
    recommendations: list[str]
    model_used: str


class LLMQueryRequest(BaseSchema):
    question: str
    context_resource_ids: list[uuid.UUID] | None = None


class LLMQueryResponse(BaseSchema):
    answer: str
    sources: list[str]


# Approvals
class ApprovalRequestCreate(BaseSchema):
    plan_id: str
    title: str
    description: str | None = None
    plan_data: dict[str, Any]


class ApprovalReviewRequest(BaseSchema):
    status: Literal["approved", "rejected", "changes_requested"]
    comments: str | None = None


class ApprovalCommentCreate(BaseSchema):
    comment: str


class ApprovalCommentResponse(BaseSchema):
    id: uuid.UUID
    approval_id: uuid.UUID
    user: str
    comment: str
    created_at: datetime


class ApprovalResponse(BaseSchema):
    id: uuid.UUID
    plan_id: str
    title: str
    description: str | None
    status: str
    requested_by: str
    reviewed_by: str | None
    review_comments: str | None
    decision_at: datetime | None
    created_at: datetime
    updated_at: datetime
    comments: list[ApprovalCommentResponse] = []


# Timeline
class TimelineSnapshotResponse(BaseSchema):
    id: uuid.UUID
    cloud_account_id: uuid.UUID
    scan_id: uuid.UUID | None
    resource_count: int
    valid_from: datetime
    valid_to: datetime | None
    changed_by: str | None
    change_reason: str | None


class TimelineDiffResponse(BaseSchema):
    id: uuid.UUID
    snapshot_from_id: uuid.UUID
    snapshot_to_id: uuid.UUID
    diff_data: dict[str, Any]
    resources_added: int
    resources_modified: int
    resources_removed: int
    created_at: datetime


# NL to IaC
class NLToIaCRequest(BaseSchema):
    description: str
    provider: Literal["aws", "gcp", "azure"] = "aws"
    generate_terraform: bool = True
    generate_pulumi: bool = True


class NLToIaCResponse(BaseSchema):
    id: uuid.UUID
    structured_spec: dict[str, Any]
    terraform_hcl: str | None
    pulumi_typescript: str | None
    validation_report: dict[str, Any]
    warnings: list[str] = []
    created_at: datetime
