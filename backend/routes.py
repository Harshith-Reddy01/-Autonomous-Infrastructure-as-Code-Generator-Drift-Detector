"""All API routes in one file.
Fix 5: Error handling on 10 high-risk write endpoints.
Fix 9: Return type annotations on all endpoints.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from auth import (
    create_access_token, get_current_user, hash_password,
    log_action, require_admin, require_operator, require_role, require_viewer, verify_password,
)
from blast_radius import predict_blast_radius
from compliance import evaluate_compliance, get_compliance_summary
from config import settings
from db import (
    ApprovalComment, ApprovalRequest, ApprovalStatus, CloudAccount, ComplianceScan,
    DriftEvent, Policy, Resource, Scan, ScanStatus, StateSnapshot, User, get_db,
)
from drift import compare_state_live, get_drift_summary
from llm import generate_nl_query_response, generate_summary
from schemas import (
    ApprovalCommentResponse, ApprovalResponse, BlastRadiusRequest, BlastRadiusResponse,
    CloudAccountCreate, CloudAccountResponse, ComplianceFindingResponse, ComplianceScanResponse,
    ComplianceSummaryResponse, CostEstimateRequest, CostEstimateResponse, CostSummaryResponse,
    DriftEventResponse, DriftSummaryResponse, LLMQueryRequest, LLMQueryResponse, LLMSummaryRequest,
    LLMSummaryResponse, NLToIaCRequest, NLToIaCResponse, PolicyCreate, PolicyResponse,
    PolicyTestRequest, PolicyTestResponse, PolicyUpdate, RemediationPlanRequest, RemediationPlanResponse,
    ResourceResponse, ScanResponse, ScanTriggerRequest, TimelineDiffResponse, TimelineSnapshotResponse,
    TokenResponse, TopologyResponse, UserResponse,
)
from services.approval_service import (
    add_comment as add_approval_comment, create_approval, get_approval_with_context, review_approval,
)
from services.cost_estimator import estimate_cost, get_cost_summary
from services.nl_to_iac import nl_to_iac
from services.policy_service import evaluate_policies, test_policy_locally
from services.timeline_service import get_diff as get_timeline_diff, get_timeline
from terraformer import post_process_terraform, run_terraformer
from topology import build_topology

logger = logging.getLogger(__name__)

# Routers
auth_router = APIRouter()
infrastructure_router = APIRouter()
drift_router = APIRouter()
compliance_router = APIRouter()
analysis_router = APIRouter()
nl_to_iac_router = APIRouter()
policy_router = APIRouter()


# =============================================================
# Helper: error handling wrappers
# =============================================================

def handle_db_error(e: Exception, operation: str) -> None:
    """Convert DB exceptions to HTTPException with appropriate status codes."""
    if isinstance(e, IntegrityError):
        logger.error(f"db_integrity_error in {operation}", exc_info=True)
        raise HTTPException(status_code=409, detail="Resource already exists or violates constraint")
    elif isinstance(e, OperationalError):
        logger.error(f"db_operational_error in {operation}", exc_info=True)
        raise HTTPException(status_code=503, detail="Database temporarily unavailable")
    else:
        logger.error(f"db_error in {operation}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


def handle_cloud_api_error(e: Exception, operation: str) -> None:
    """Convert cloud provider API errors to HTTPException."""
    logger.error(f"cloud_api_error in {operation}", exc_info=True)
    if "credentials" in str(e).lower() or "unauthorized" in str(e).lower():
        raise HTTPException(status_code=401, detail="Cloud provider credentials invalid")
    elif "rate" in str(e).lower() or "throttl" in str(e).lower():
        raise HTTPException(status_code=429, detail="Cloud provider rate limit exceeded")
    elif "timeout" in str(e).lower():
        raise HTTPException(status_code=504, detail="Cloud provider request timed out")
    else:
        raise HTTPException(status_code=502, detail=f"Cloud provider error: {str(e)[:200]}")


def handle_llm_error(e: Exception, operation: str) -> None:
    """Convert LLM/Ollama errors to HTTPException."""
    logger.error(f"llm_error in {operation}", exc_info=True)
    if "timeout" in str(e).lower():
        raise HTTPException(status_code=504, detail="LLM request timed out")
    elif "unavailable" in str(e).lower() or "connection" in str(e).lower():
        raise HTTPException(status_code=503, detail="LLM service unavailable")
    else:
        raise HTTPException(status_code=500, detail=f"LLM error: {str(e)[:200]}")


# =============================================================
# AUTH
# =============================================================

@auth_router.post("/login", response_model=TokenResponse)
async def login(payload: dict, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    """Login endpoint. Accepts credentials in JSON body (NOT query params)."""
    username = payload.get("username")
    password = payload.get("password")
    if not username or not password:
        raise HTTPException(
            status_code=422,
            detail="Both 'username' and 'password' are required in request body"
        )
    try:
        result = await db.execute(select(User).where(User.username == username))
        user = result.scalar_one_or_none()
        if not user or not user.hashed_password or not verify_password(password, user.hashed_password):
            raise HTTPException(status_code=401, detail="Invalid credentials")
        token = create_access_token({"sub": user.username, "role": user.role, "user_id": str(user.id)})
        user.last_login = datetime.utcnow()
        await db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "login")

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.jwt_expiry_minutes * 60,
        user=UserResponse(
            id=user.id,
            username=user.username,
            email=user.email,
            role=user.role,
            is_active=user.is_active,
            created_at=user.created_at,
            last_login=user.last_login,
        ),
    )


@auth_router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse(
        id=user.id, username=user.username, email=user.email,
        role=user.role, is_active=user.is_active,
        created_at=user.created_at, last_login=user.last_login,
    )


# =============================================================
# INFRASTRUCTURE
# =============================================================

@infrastructure_router.get("/cloud-accounts", response_model=list[CloudAccountResponse])
async def list_cloud_accounts(db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> list[CloudAccountResponse]:
    try:
        result = await db.execute(select(CloudAccount).order_by(CloudAccount.provider, CloudAccount.account_id))
        return [CloudAccountResponse.model_validate(c) for c in result.scalars().all()]
    except SQLAlchemyError as e:
        handle_db_error(e, "list_cloud_accounts")


@infrastructure_router.post("/cloud-accounts", response_model=CloudAccountResponse, status_code=201)
async def create_cloud_account(
    payload: CloudAccountCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> CloudAccountResponse:
    try:
        account = CloudAccount(**payload.model_dump())
        db.add(account)
        await db.commit()
        await db.refresh(account)
        await log_action(db, user, "create_cloud_account", resource_id=account.account_id)
        return CloudAccountResponse.model_validate(account)
    except HTTPException:
        raise
    except IntegrityError as e:
        handle_db_error(e, "create_cloud_account")
    except SQLAlchemyError as e:
        handle_db_error(e, "create_cloud_account")


@infrastructure_router.post("/scans", response_model=list[ScanResponse], status_code=202)
async def trigger_scan(
    payload: ScanTriggerRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> list[ScanResponse]:
    try:
        q = select(CloudAccount).where(CloudAccount.provider == payload.provider)
        if payload.account_ids:
            q = q.where(CloudAccount.account_id.in_(payload.account_ids))
        accounts = (await db.execute(q)).scalars().all()
        if not accounts:
            raise HTTPException(status_code=404, detail=f"No configured accounts for provider {payload.provider}")

        created = []
        for acc in accounts:
            scan = Scan(
                cloud_account_id=acc.id,
                provider=payload.provider,
                status=ScanStatus.PENDING,
                scan_type=payload.scan_type,
                regions=payload.regions or acc.regions or ["us-east-1"],
                initiator=user.username,
            )
            db.add(scan)
            await db.commit()
            await db.refresh(scan)
            try:
                from tasks import scan_account_task
                scan_account_task.delay(str(scan.id))
            except Exception as e:
                logger.warning(f"Failed to enqueue scan task: {e}")
            created.append(scan)

        await log_action(db, user, "trigger_scan", details={"provider": payload.provider.value, "count": len(created)})
        return [ScanResponse.model_validate(s) for s in created]
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "trigger_scan")


@infrastructure_router.get("/scans", response_model=list[ScanResponse])
async def list_scans(
    provider: str | None = None,
    status: str | None = None,
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> list[ScanResponse]:
    try:
        q = select(Scan).order_by(Scan.created_at.desc()).limit(limit)
        if provider:
            q = q.where(Scan.provider == CloudProvider(provider))
        if status:
            q = q.where(Scan.status == ScanStatus(status))
        return [ScanResponse.model_validate(s) for s in (await db.execute(q)).scalars().all()]
    except SQLAlchemyError as e:
        handle_db_error(e, "list_scans")


@infrastructure_router.get("/scans/{scan_id}", response_model=ScanResponse)
async def get_scan(scan_id: UUID, db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> ScanResponse:
    try:
        scan = (await db.execute(select(Scan).where(Scan.id == scan_id))).scalar_one_or_none()
        if not scan:
            raise HTTPException(status_code=404, detail="Scan not found")
        return ScanResponse.model_validate(scan)
    except SQLAlchemyError as e:
        handle_db_error(e, "get_scan")


@infrastructure_router.get("/resources", response_model=list[ResourceResponse])
async def list_resources(
    provider: str | None = None,
    limit: int = Query(100, le=1000),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> list[ResourceResponse]:
    try:
        q = select(Resource).order_by(Resource.created_at.desc()).limit(limit)
        if provider:
            q = q.where(Resource.provider == CloudProvider(provider))
        return [ResourceResponse.model_validate(r) for r in (await db.execute(q)).scalars().all()]
    except SQLAlchemyError as e:
        handle_db_error(e, "list_resources")


@infrastructure_router.get("/topology", response_model=TopologyResponse)
async def get_topology(cloud_account_id: UUID | None = None, db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> TopologyResponse:
    try:
        return await build_topology(db, cloud_account_id)
    except SQLAlchemyError as e:
        handle_db_error(e, "get_topology")


@infrastructure_router.post("/scans/{scan_id}/terraform")
async def generate_terraform(scan_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(require_operator)) -> dict:
    try:
        scan = (await db.execute(select(Scan).where(Scan.id == scan_id))).scalar_one_or_none()
        if not scan:
            raise HTTPException(status_code=404, detail="Scan not found")
        output_dir = f"{settings.terraformer_output_dir}/{scan_id}"
        try:
            tf_result = await run_terraformer(
                provider=scan.provider,
                resources=["vpc", "subnet", "security_group", "iam_role", "rds", "s3"],
                regions=scan.regions,
                output_dir=output_dir,
            )
            post = await post_process_terraform(output_dir)
        except FileNotFoundError as e:
            raise HTTPException(status_code=500, detail=f"Terraformer not installed: {e}")
        except Exception as e:
            handle_cloud_api_error(e, "generate_terraform")
        scan.output_dir = output_dir
        scan.status = ScanStatus.COMPLETED
        await db.commit()
        return {"scan_id": str(scan_id), "terraform": tf_result, "post_processing": post}
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "generate_terraform")


# =============================================================
# TIMELINE
# =============================================================

@infrastructure_router.get("/timeline", response_model=list[TimelineSnapshotResponse])
async def get_timeline_endpoint(
    cloud_account_id: UUID | None = None,
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> list[TimelineSnapshotResponse]:
    try:
        snapshots = await get_timeline(db, cloud_account_id, limit)
        return [TimelineSnapshotResponse(**s) for s in snapshots]
    except SQLAlchemyError as e:
        handle_db_error(e, "get_timeline")


@infrastructure_router.get("/timeline/{snapshot_id}/diff", response_model=TimelineDiffResponse)
async def get_timeline_diff_endpoint(snapshot_id: UUID, db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> TimelineDiffResponse:
    try:
        diff = await get_timeline_diff(db, snapshot_id)
        if not diff:
            raise HTTPException(status_code=404, detail="Diff not found")
        return TimelineDiffResponse(**diff)
    except SQLAlchemyError as e:
        handle_db_error(e, "get_timeline_diff")


# =============================================================
# DRIFT
# =============================================================

@drift_router.get("/events", response_model=list[DriftEventResponse])
async def list_drift_events(
    severity: str | None = None,
    remediated: bool | None = None,
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> list[DriftEventResponse]:
    try:
        q = select(DriftEvent).order_by(DriftEvent.detected_at.desc()).limit(limit)
        if severity:
            q = q.where(DriftEvent.severity == severity)
        if remediated is not None:
            q = q.where(DriftEvent.remediated == remediated)
        return [DriftEventResponse.model_validate(e) for e in (await db.execute(q)).scalars().all()]
    except SQLAlchemyError as e:
        handle_db_error(e, "list_drift_events")


@drift_router.get("/summary", response_model=DriftSummaryResponse)
async def drift_summary(db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> DriftSummaryResponse:
    try:
        return await get_drift_summary(db)
    except SQLAlchemyError as e:
        handle_db_error(e, "drift_summary")


@drift_router.post("/detect")
async def trigger_drift_detection(db: AsyncSession = Depends(get_db), user: User = Depends(require_operator), background: bool = True) -> dict:
    try:
        if background:
            try:
                from tasks import drift_check_task
                drift_check_task.delay()
            except Exception as e:
                logger.warning(f"Failed to enqueue drift check: {e}")
            return {"status": "scheduled"}
        else:
            try:
                events = await compare_state_live(db, incremental=settings.drift_incremental)
            except Exception as e:
                handle_cloud_api_error(e, "trigger_drift_detection")
            return {"status": "completed", "events_created": len(events)}
    except HTTPException:
        raise


@drift_router.post("/remediate", response_model=RemediationPlanResponse)
async def create_remediation_plan(
    payload: RemediationPlanRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> RemediationPlanResponse:
    try:
        result = (await db.execute(select(DriftEvent).where(DriftEvent.id.in_(payload.drift_event_ids)))).scalars().all()
        if not result:
            raise HTTPException(status_code=404, detail="No events found")

        plan_resources = []
        for event in result:
            if payload.action == "restore_state":
                plan_resources.append({
                    "action": "update",
                    "resource_id": str(event.resource_id),
                    "attribute": event.attribute_name,
                    "new_value": event.declared_value,
                })
        plan_json = {"resource_changes": plan_resources}
        plan_id = str(uuid.uuid4())
        explanation = ""
        try:
            llm = await generate_summary(json.dumps(plan_json), context="drift")
            explanation = llm["summary"]
        except Exception as e:
            handle_llm_error(e, "create_remediation_plan")

        return RemediationPlanResponse(
            plan_id=plan_id,
            terraform_plan=json.dumps(plan_json, indent=2),
            explanation=explanation,
            estimated_impact={"resources_affected": len(result)},
        )
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "create_remediation_plan")


# =============================================================
# COMPLIANCE
# =============================================================

@compliance_router.get("/scans", response_model=list[ComplianceScanResponse])
async def list_compliance_scans(
    provider: str | None = None,
    limit: int = Query(50, le=200),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> list[ComplianceScanResponse]:
    try:
        q = select(ComplianceScan).order_by(ComplianceScan.created_at.desc()).limit(limit)
        if provider:
            q = q.where(ComplianceScan.provider == CloudProvider(provider))
        return [ComplianceScanResponse.model_validate(s) for s in (await db.execute(q)).scalars().all()]
    except SQLAlchemyError as e:
        handle_db_error(e, "list_compliance_scans")


@compliance_router.post("/scans", response_model=ComplianceScanResponse, status_code=202)
async def trigger_compliance_scan(
    cloud_account_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> ComplianceScanResponse:
    try:
        from tasks import compliance_scan_task
        account = (await db.execute(select(CloudAccount).where(CloudAccount.id == cloud_account_id))).scalar_one_or_none()
        if not account:
            raise HTTPException(status_code=404, detail="Account not found")
        scan = ComplianceScan(
            cloud_account_id=cloud_account_id,
            provider=account.provider,
            framework=f"cis-{account.provider.value}-2.0",
            status=ScanStatus.PENDING,
        )
        db.add(scan)
        await db.commit()
        await db.refresh(scan)
        try:
            compliance_scan_task.delay(str(scan.id))
        except Exception as e:
            logger.warning(f"Failed to enqueue compliance scan: {e}")
        return ComplianceScanResponse.model_validate(scan)
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "trigger_compliance_scan")


@compliance_router.get("/summary", response_model=ComplianceSummaryResponse)
async def compliance_summary(db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> ComplianceSummaryResponse:
    try:
        return await get_compliance_summary(db)
    except SQLAlchemyError as e:
        handle_db_error(e, "compliance_summary")


@compliance_router.get("/findings", response_model=list[ComplianceFindingResponse])
async def list_findings(
    scan_id: UUID | None = None,
    severity: str | None = None,
    status: str | None = None,
    limit: int = Query(100, le=500),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> list[ComplianceFindingResponse]:
    try:
        from db import ComplianceFinding, ComplianceStatus
        q = select(ComplianceFinding).order_by(ComplianceFinding.created_at.desc()).limit(limit)
        if scan_id:
            q = q.where(ComplianceFinding.scan_id == scan_id)
        if severity:
            q = q.where(ComplianceFinding.severity == severity)
        if status:
            q = q.where(ComplianceFinding.status == ComplianceStatus(status))
        return [ComplianceFindingResponse.model_validate(f) for f in (await db.execute(q)).scalars().all()]
    except SQLAlchemyError as e:
        handle_db_error(e, "list_findings")


# =============================================================
# POLICIES
# =============================================================

@policy_router.get("", response_model=list[PolicyResponse])
async def list_policies(db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> list[PolicyResponse]:
    try:
        result = await db.execute(select(Policy).order_by(Policy.name))
        return [PolicyResponse.model_validate(p) for p in result.scalars().all()]
    except SQLAlchemyError as e:
        handle_db_error(e, "list_policies")


@policy_router.get("/{policy_id}", response_model=PolicyResponse)
async def get_policy(policy_id: UUID, db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> PolicyResponse:
    try:
        policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
        if not policy:
            raise HTTPException(status_code=404, detail="Policy not found")
        return PolicyResponse.model_validate(policy)
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "get_policy")


@policy_router.post("", response_model=PolicyResponse, status_code=201)
async def create_policy(
    payload: PolicyCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin),
) -> PolicyResponse:
    try:
        policy = Policy(
            name=payload.name,
            description=payload.description,
            provider=CloudProvider(payload.provider) if payload.provider else None,
            severity=payload.severity,
            rego_content=payload.rego_content,
            enabled=True,
            version=1,
            author=user.username,
        )
        db.add(policy)
        await db.commit()
        await db.refresh(policy)
        try:
            from services.policy_service import save_policy_to_disk
            save_policy_to_disk(policy.name, policy.rego_content)
        except Exception as e:
            logger.warning(f"Failed to save policy to disk: {e}")
        return PolicyResponse.model_validate(policy)
    except HTTPException:
        raise
    except IntegrityError as e:
        handle_db_error(e, "create_policy")
    except SQLAlchemyError as e:
        handle_db_error(e, "create_policy")


@policy_router.put("/{policy_id}", response_model=PolicyResponse)
async def update_policy(
    policy_id: UUID,
    payload: PolicyUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
) -> PolicyResponse:
    try:
        policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
        if not policy:
            raise HTTPException(status_code=404, detail="Policy not found")
        update_data = payload.model_dump(exclude_unset=True)
        for k, v in update_data.items():
            if v is not None and hasattr(policy, k):
                setattr(policy, k, v)
        policy.version += 1
        await db.commit()
        await db.refresh(policy)
        try:
            from services.policy_service import save_policy_to_disk
            save_policy_to_disk(policy.name, policy.rego_content)
        except Exception as e:
            logger.warning(f"Failed to save policy to disk: {e}")
        return PolicyResponse.model_validate(policy)
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "update_policy")


@policy_router.delete("/{policy_id}", status_code=200)
async def delete_policy(policy_id: UUID, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)) -> None:
    try:
        policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
        if not policy:
            raise HTTPException(status_code=404, detail="Policy not found")
        try:
            from services.policy_service import delete_policy_from_disk
            delete_policy_from_disk(policy.name)
        except Exception as e:
            logger.warning(f"Failed to delete policy from disk: {e}")
        await db.delete(policy)
        await db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "delete_policy")


@policy_router.post("/test", response_model=PolicyTestResponse)
async def test_policy(
    payload: PolicyTestRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> PolicyTestResponse:
    try:
        if not payload.rego_content:
            raise HTTPException(status_code=422, detail="rego_content is required")
        return await test_policy_locally(payload.rego_content, payload.input_data)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("policy_test_error", exc_info=True)
        raise HTTPException(status_code=400, detail=f"Rego evaluation error: {str(e)[:200]}")


# =============================================================
# ANALYSIS
# =============================================================

@analysis_router.post("/blast-radius", response_model=BlastRadiusResponse)
async def predict_blast(
    payload: BlastRadiusRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> BlastRadiusResponse:
    try:
        return await predict_blast_radius(
            db,
            payload.plan_json,
            include_cost=payload.include_cost,
            include_compliance=payload.include_compliance,
        )
    except HTTPException:
        raise
    except Exception as e:
        if "gnn" in str(e).lower() or "inference" in str(e).lower():
            raise HTTPException(status_code=503, detail="GNN inference service unavailable")
        logger.error("blast_radius_error", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Blast radius calculation error: {str(e)[:200]}")


@analysis_router.post("/cost/estimate", response_model=CostEstimateResponse)
async def cost_estimate(
    payload: CostEstimateRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> CostEstimateResponse:
    try:
        return await estimate_cost(db, plan_input=payload.plan_json, resource_id=payload.resource_id)
    except HTTPException:
        raise
    except Exception as e:
        if "infracost" in str(e).lower():
            raise HTTPException(status_code=500, detail="Infracost CLI not installed")
        logger.error("cost_estimate_error", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Cost estimation error: {str(e)[:200]}")


@analysis_router.get("/cost/summary", response_model=CostSummaryResponse)
async def cost_summary(db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> CostSummaryResponse:
    try:
        return await get_cost_summary(db)
    except SQLAlchemyError as e:
        handle_db_error(e, "cost_summary")


@analysis_router.post("/llm/summary", response_model=LLMSummaryResponse)
async def llm_summary(
    payload: LLMSummaryRequest,
    _: User = Depends(require_viewer),
) -> LLMSummaryResponse:
    try:
        return await generate_summary(payload.plan_json, payload.context)
    except HTTPException:
        raise
    except Exception as e:
        handle_llm_error(e, "llm_summary")


@analysis_router.post("/llm/query", response_model=LLMQueryResponse)
async def llm_query(
    payload: LLMQueryRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> LLMQueryResponse:
    try:
        if not payload.question:
            raise HTTPException(status_code=422, detail="question is required")
        return await generate_nl_query_response(db, payload.question, payload.context_resource_ids)
    except HTTPException:
        raise
    except Exception as e:
        handle_llm_error(e, "llm_query")


# =============================================================
# APPROVALS
# =============================================================

@analysis_router.post("/approvals", response_model=ApprovalResponse, status_code=201)
async def create_approval_endpoint(
    payload: dict,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> ApprovalResponse:
    try:
        if not payload.get("plan_id") or not payload.get("title"):
            raise HTTPException(status_code=422, detail="plan_id and title are required")
        approval = await create_approval(
            db,
            plan_id=payload["plan_id"],
            title=payload["title"],
            description=payload.get("description"),
            plan_data=payload.get("plan_data", {}),
            requested_by=user.username,
            blast_radius_id=payload.get("blast_radius_id"),
            cost_estimate_id=payload.get("cost_estimate_id"),
            llm_summary=payload.get("llm_summary"),
        )
        return await get_approval_with_context(db, approval.id)
    except HTTPException:
        raise
    except IntegrityError as e:
        handle_db_error(e, "create_approval")
    except SQLAlchemyError as e:
        handle_db_error(e, "create_approval")


@analysis_router.get("/approvals", response_model=list[ApprovalResponse])
async def list_approvals(
    status: str | None = None,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_viewer),
) -> list[ApprovalResponse]:
    try:
        q = select(ApprovalRequest).order_by(ApprovalRequest.created_at.desc())
        if status:
            q = q.where(ApprovalRequest.status == ApprovalStatus(status.upper()))
        approvals = (await db.execute(q)).scalars().all()
        return [await get_approval_with_context(db, a.id) for a in approvals]
    except (ValueError, SQLAlchemyError) as e:
        handle_db_error(e, "list_approvals")


@analysis_router.get("/approvals/{approval_id}", response_model=ApprovalResponse)
async def get_approval(approval_id: UUID, db: AsyncSession = Depends(get_db), _: User = Depends(require_viewer)) -> ApprovalResponse:
    try:
        return await get_approval_with_context(db, approval_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Approval not found")
    except SQLAlchemyError as e:
        handle_db_error(e, "get_approval")


@analysis_router.post("/approvals/{approval_id}/review", response_model=ApprovalResponse)
async def review_approval_endpoint(
    approval_id: UUID,
    payload: dict,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> ApprovalResponse:
    try:
        if not payload.get("status"):
            raise HTTPException(status_code=422, detail="status is required")
        await review_approval(db, approval_id, payload["status"], user.username, payload.get("comments"))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "review_approval")
    return await get_approval_with_context(db, approval_id)


@analysis_router.post("/approvals/{approval_id}/comments", response_model=ApprovalCommentResponse, status_code=201)
async def add_comment_endpoint(
    approval_id: UUID,
    payload: dict,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_viewer),
) -> ApprovalCommentResponse:
    try:
        comment_text = payload.get("comment", "")
        if not comment_text:
            raise HTTPException(status_code=422, detail="comment is required")
        c = await add_approval_comment(db, approval_id, user.username, comment_text)
        return ApprovalCommentResponse(
            id=c.id, approval_id=c.approval_id, user=c.user,
            comment=c.comment, created_at=c.created_at,
        )
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        handle_db_error(e, "add_approval_comment")


# =============================================================
# NL to IaC
# =============================================================

@nl_to_iac_router.post("", response_model=NLToIaCResponse)
async def nl_to_iac_endpoint(
    payload: NLToIaCRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_operator),
) -> NLToIaCResponse:
    try:
        if not payload.description:
            raise HTTPException(status_code=422, detail="description is required")
        return await nl_to_iac(
            db,
            description=payload.description,
            provider=payload.provider,
            user=user.username,
        )
    except HTTPException:
        raise
    except Exception as e:
        handle_llm_error(e, "nl_to_iac")
