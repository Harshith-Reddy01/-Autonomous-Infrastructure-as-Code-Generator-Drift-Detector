"""Timeline service - versioned infrastructure state history with diffs."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db import Resource, StateDiff, StateSnapshot

logger = logging.getLogger(__name__)


async def create_snapshot(
    db: AsyncSession,
    cloud_account_id: UUID,
    scan_id: UUID | None,
    resources: list[Resource],
    changed_by: str | None = None,
    change_reason: str | None = None,
) -> StateSnapshot:
    """Create a new snapshot and close the previous active one."""
    snapshot_data = {
        "resource_count": len(resources),
        "resources": [
            {
                "external_id": r.external_id,
                "type": r.resource_type.value if hasattr(r.resource_type, 'value') else str(r.resource_type),
                "name": r.name,
                "region": r.region,
                "attributes": r.attributes,
                "tags": r.tags,
            }
            for r in resources
        ],
    }
    previous_query = (
        select(StateSnapshot)
        .where(StateSnapshot.cloud_account_id == cloud_account_id, StateSnapshot.valid_to.is_(None))
        .order_by(StateSnapshot.valid_from.desc())
        .limit(1)
    )
    previous = (await db.execute(previous_query)).scalar_one_or_none()
    snapshot = StateSnapshot(
        cloud_account_id=cloud_account_id,
        scan_id=scan_id,
        snapshot_data=snapshot_data,
        resource_count=len(resources),
        changed_by=changed_by,
        change_reason=change_reason,
    )
    db.add(snapshot)
    await db.flush()
    if previous:
        previous.valid_to = snapshot.valid_from
        diff = await _compute_diff(previous.snapshot_data, snapshot_data)
        diff_record = StateDiff(
            snapshot_from_id=previous.id,
            snapshot_to_id=snapshot.id,
            diff_data=diff,
            resources_added=diff["summary"]["added"],
            resources_modified=diff["summary"]["modified"],
            resources_removed=diff["summary"]["removed"],
        )
        db.add(diff_record)
    await db.commit()
    await db.refresh(snapshot)
    return snapshot


async def get_timeline(db: AsyncSession, cloud_account_id: UUID | None = None, limit: int = 50) -> list[dict[str, Any]]:
    query = select(StateSnapshot).order_by(StateSnapshot.valid_from.desc()).limit(limit)
    if cloud_account_id:
        query = query.where(StateSnapshot.cloud_account_id == cloud_account_id)
    snapshots = (await db.execute(query)).scalars().all()
    return [
        {
            "id": str(s.id),
            "cloud_account_id": str(s.cloud_account_id),
            "scan_id": str(s.scan_id) if s.scan_id else None,
            "resource_count": s.resource_count,
            "valid_from": s.valid_from.isoformat() if s.valid_from else None,
            "valid_to": s.valid_to.isoformat() if s.valid_to else None,
            "changed_by": s.changed_by,
            "change_reason": s.change_reason,
        }
        for s in snapshots
    ]


async def get_diff(db: AsyncSession, snapshot_id: UUID) -> dict[str, Any] | None:
    query = select(StateDiff).where(
        (StateDiff.snapshot_from_id == snapshot_id) | (StateDiff.snapshot_to_id == snapshot_id)
    )
    diff = (await db.execute(query)).scalars().first()
    if not diff:
        return None
    return {
        "id": str(diff.id),
        "snapshot_from_id": str(diff.snapshot_from_id),
        "snapshot_to_id": str(diff.snapshot_to_id),
        "diff_data": diff.diff_data,
        "resources_added": diff.resources_added,
        "resources_modified": diff.resources_modified,
        "resources_removed": diff.resources_removed,
        "created_at": diff.created_at.isoformat(),
    }


async def _compute_diff(from_data: dict, to_data: dict) -> dict[str, Any]:
    from_map = {r["external_id"]: r for r in from_data.get("resources", [])}
    to_map = {r["external_id"]: r for r in to_data.get("resources", [])}
    added_ids = set(to_map) - set(from_map)
    removed_ids = set(from_map) - set(to_map)
    common_ids = set(from_map) & set(to_map)
    added = [to_map[i] for i in added_ids]
    removed = [from_map[i] for i in removed_ids]
    modified = []
    for rid in common_ids:
        old = from_map[rid]
        new = to_map[rid]
        changes = {}
        all_keys = set(old.keys()) | set(new.keys())
        for k in all_keys:
            if k == "attributes":
                old_attrs = old.get("attributes", {})
                new_attrs = new.get("attributes", {})
                if old_attrs != new_attrs:
                    attr_changes = {}
                    all_a = set(old_attrs.keys()) | set(new_attrs.keys())
                    for ak in all_a:
                        if old_attrs.get(ak) != new_attrs.get(ak):
                            attr_changes[ak] = {"old": old_attrs.get(ak), "new": new_attrs.get(ak)}
                    if attr_changes:
                        changes["attributes"] = attr_changes
            elif old.get(k) != new.get(k):
                changes[k] = {"old": old.get(k), "new": new.get(k)}
        if changes:
            modified.append({"external_id": rid, "name": new.get("name"), "changes": changes})
    return {
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "modified": len(modified),
        },
        "added": added,
        "removed": removed,
        "modified": modified,
    }
