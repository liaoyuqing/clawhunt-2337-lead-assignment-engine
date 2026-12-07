"""sales assignment rules, leads, ownership logs"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_lead_assignment"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sales_assignment_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("conditions", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("strategy", sa.String(length=24), nullable=False),
        sa.Column("member_user_ids", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("work_hours", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("strategy IN ('round_robin', 'least_holding', 'fixed_user')", name="ck_sar_strategy"),
        sa.CheckConstraint("priority >= 0", name="ck_sar_priority"),
        sa.CheckConstraint("jsonb_typeof(member_user_ids) = 'array'", name="ck_sar_members_array"),
    )
    op.create_index("ix_sales_assignment_rules_org_id", "sales_assignment_rules", ["org_id"])
    op.create_index("ix_sar_org_priority", "sales_assignment_rules", ["org_id", "priority"])

    op.create_table(
        "leads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lead_no", sa.String(length=64), nullable=False),
        sa.Column("source_channel", sa.String(length=32), nullable=False),
        sa.Column("industry", sa.String(length=64), nullable=False),
        sa.Column("intent_space_type", sa.String(length=32), nullable=False),
        sa.Column("intent_seats", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("assigned_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assignment_rule_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assignment_strategy", sa.String(length=24), nullable=True),
        sa.Column("pool_reason", sa.String(length=64), nullable=True),
        sa.Column("pooled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deferred_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('new', 'pending_assignment', 'assigned', 'public_sea')", name="ck_lead_status"),
        sa.CheckConstraint("intent_seats >= 0", name="ck_lead_seats"),
        sa.ForeignKeyConstraint(["assignment_rule_id"], ["sales_assignment_rules.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_leads_org_id", "leads", ["org_id"])
    op.create_index("ix_leads_org_status", "leads", ["org_id", "status"])
    op.create_index("ix_leads_assignee_status", "leads", ["assigned_user_id", "status"])

    op.create_table(
        "lead_ownership_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lead_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("strategy", sa.String(length=24), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.CheckConstraint("action IN ('assign', 'to_public_sea', 'defer')", name="ck_log_action"),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_lead_ownership_logs_org_id", "lead_ownership_logs", ["org_id"])
    op.create_index("ix_logs_lead_created", "lead_ownership_logs", ["lead_id", "created_at"])


def downgrade() -> None:
    op.drop_table("lead_ownership_logs")
    op.drop_table("leads")
    op.drop_table("sales_assignment_rules")
