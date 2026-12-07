"""Shared fictional fixtures and helpers for the engine tests."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.engine import assign_lead
from app.models import (
    Lead,
    LeadOwnershipLog,
    LeadStatus,
    SalesAssignmentRule,
)

TZ = ZoneInfo("Asia/Shanghai")
ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
OTHER_SITE_ID = uuid.UUID("33333333-3333-4333-8333-333333333333")
FROZEN_NOON = datetime(2026, 12, 8, 12, 0, tzinfo=TZ)


def make_rule(
    db: Session,
    *,
    strategy: str,
    members: list[uuid.UUID],
    priority: int = 10,
    conditions: dict | None = None,
    work_hours: dict | None = None,
    enabled: bool = True,
    name: str | None = None,
    site_id: uuid.UUID | None = None,
    org_id: uuid.UUID = ORG_ID,
) -> SalesAssignmentRule:
    rule = SalesAssignmentRule(
        org_id=org_id,
        site_id=site_id,
        name=name or f"rule-{strategy}",
        priority=priority,
        enabled=enabled,
        conditions=conditions or {},
        strategy=strategy,
        member_user_ids=[str(member) for member in members],
        work_hours=work_hours,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def make_lead(
    db: Session,
    *,
    lead_no: str,
    source_channel: str = "official_site",
    industry: str = "manufacturing",
    intent_space_type: str = "private_office",
    intent_seats: int = 4,
    site_id: uuid.UUID | None = SITE_ID,
    status: str = LeadStatus.NEW,
    assigned_user_id: uuid.UUID | None = None,
    org_id: uuid.UUID = ORG_ID,
    created_at: datetime | None = None,
) -> Lead:
    lead = Lead(
        org_id=org_id,
        site_id=site_id,
        lead_no=lead_no,
        source_channel=source_channel,
        industry=industry,
        intent_space_type=intent_space_type,
        intent_seats=intent_seats,
        status=status,
        assigned_user_id=assigned_user_id,
        assigned_at=created_at if assigned_user_id else None,
        created_at=created_at,
        updated_at=created_at,
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return lead


def seed_held_lead(
    db: Session,
    *,
    lead_no: str,
    user_id: uuid.UUID,
    org_id: uuid.UUID = ORG_ID,
) -> Lead:
    return make_lead(
        db,
        lead_no=lead_no,
        status=LeadStatus.ASSIGNED,
        assigned_user_id=user_id,
        org_id=org_id,
        created_at=datetime(2026, 12, 7, 9, 0, tzinfo=TZ),
    )


def assign(
    db: Session,
    lead: Lead | uuid.UUID,
    *,
    iam,
    redis_client,
    settings,
    now: datetime | None = None,
):
    return assign_lead(
        db, lead, iam=iam, redis=redis_client, settings=settings,
        now=now or FROZEN_NOON,
    )


def logs_for(db: Session, lead_id: uuid.UUID, action: str | None = None) -> list[LeadOwnershipLog]:
    stmt = select(LeadOwnershipLog).where(LeadOwnershipLog.lead_id == lead_id)
    if action is not None:
        stmt = stmt.where(LeadOwnershipLog.action == action)
    return list(db.execute(stmt.order_by(LeadOwnershipLog.created_at.asc())).scalars())


def assignment_counts(db: Session) -> dict[uuid.UUID, int]:
    rows = db.execute(
        select(Lead.assigned_user_id, func.count(Lead.id))
        .where(Lead.status == LeadStatus.ASSIGNED, Lead.deleted_at.is_(None))
        .group_by(Lead.assigned_user_id)
    ).all()
    return {user_id: int(count) for user_id, count in rows}

