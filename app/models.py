"""SQLAlchemy 2 models: assignment rules, leads, ownership logs."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LeadStatus:
    NEW = "new"
    PENDING = "pending_assignment"
    ASSIGNED = "assigned"
    PUBLIC_SEA = "public_sea"


class LogAction:
    ASSIGN = "assign"
    TO_PUBLIC_SEA = "to_public_sea"
    DEFER = "defer"


STRATEGY_ROUND_ROBIN = "round_robin"
STRATEGY_LEAST_HOLDING = "least_holding"
STRATEGY_FIXED_USER = "fixed_user"
STRATEGIES = (STRATEGY_ROUND_ROBIN, STRATEGY_LEAST_HOLDING, STRATEGY_FIXED_USER)


class SalesAssignmentRule(TimestampMixin, Base):
    """Rule row consumed by the engine (configuration UI/API is out of scope)."""

    __tablename__ = "sales_assignment_rules"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    conditions: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    strategy: Mapped[str] = mapped_column(String(24), nullable=False)
    member_user_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    work_hours: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "strategy IN ('round_robin', 'least_holding', 'fixed_user')",
            name="ck_sar_strategy",
        ),
        CheckConstraint("priority >= 0", name="ck_sar_priority"),
        CheckConstraint("jsonb_typeof(member_user_ids) = 'array'", name="ck_sar_members_array"),
        Index("ix_sar_org_priority", "org_id", "priority"),
    )


class Lead(TimestampMixin, Base):
    __tablename__ = "leads"

    lead_no: Mapped[str] = mapped_column(String(64), nullable=False)
    source_channel: Mapped[str] = mapped_column(String(32), nullable=False)
    industry: Mapped[str] = mapped_column(String(64), nullable=False)
    intent_space_type: Mapped[str] = mapped_column(String(32), nullable=False)
    intent_seats: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default=LeadStatus.NEW)
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assignment_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_assignment_rules.id", ondelete="SET NULL"), nullable=True
    )
    assignment_strategy: Mapped[str | None] = mapped_column(String(24), nullable=True)
    pool_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pooled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deferred_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('new', 'pending_assignment', 'assigned', 'public_sea')",
            name="ck_lead_status",
        ),
        CheckConstraint("intent_seats >= 0", name="ck_lead_seats"),
        Index("ix_leads_org_status", "org_id", "status"),
        Index("ix_leads_assignee_status", "assigned_user_id", "status"),
    )


class LeadOwnershipLog(TimestampMixin, Base):
    __tablename__ = "lead_ownership_logs"

    lead_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    rule_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    strategy: Mapped[str | None] = mapped_column(String(24), nullable=True)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint(
            "action IN ('assign', 'to_public_sea', 'defer')",
            name="ck_log_action",
        ),
        Index("ix_logs_lead_created", "lead_id", "created_at"),
    )

