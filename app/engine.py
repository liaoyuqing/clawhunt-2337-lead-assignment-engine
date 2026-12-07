"""assign_lead(): deterministic, lock-protected lead assignment.

Critical section order:
  1. SELECT ... FOR UPDATE on the lead row (same lead never assigned twice).
  2. Match the first enabled rule by (priority, id) and its conditions.
  3. Outside its work hours -> status pending_assignment + defer log.
  4. Acquire the Redis lock for this rule, re-read holding counts, pick a member,
     write the lead and the ownership log, commit, release the lock.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from redis import Redis
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .iam import STATUS_ACTIVE, STATUS_DISABLED, STATUS_ON_LEAVE, IamDirectory
from .locks import RedisDistributedLock, assignment_lock_key, next_round_robin_slot
from .models import (
    Lead,
    LeadOwnershipLog,
    LeadStatus,
    LogAction,
    STRATEGIES,
    STRATEGY_FIXED_USER,
    STRATEGY_LEAST_HOLDING,
    STRATEGY_ROUND_ROBIN,
    SalesAssignmentRule,
)
from .rules import first_matching_rule
from .work_hours import is_open, next_window_start, parse_work_hours

REASON_ALREADY_ASSIGNED = "already_assigned"
REASON_ALREADY_IN_POOL = "already_in_public_sea"
REASON_NO_RULE = "no_rule_matched"
REASON_OUTSIDE_HOURS = "outside_work_hours"
REASON_ALL_UNAVAILABLE = "all_members_unavailable"
REASON_FIXED_UNAVAILABLE = "fixed_user_unavailable"
REASON_HOLDING_LIMIT = "holding_limit"
REASON_ON_LEAVE = "on_leave"
REASON_DISABLED = "disabled"
REASON_UNKNOWN_MEMBER = "unknown_member"
REASON_NO_MEMBERS = "no_members_configured"


class LeadNotFoundError(LookupError):
    pass


class LeadDeletedError(LookupError):
    pass


@dataclass(frozen=True)
class AssignmentOutcome:
    lead_id: uuid.UUID
    status: str
    assigned_user_id: uuid.UUID | None
    rule_id: uuid.UUID | None
    strategy: str | None
    reason: str
    reason_text: str
    assigned_at: datetime | None = None
    next_assignment_at: datetime | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "lead_id": str(self.lead_id),
            "status": self.status,
            "assigned_user_id": None if self.assigned_user_id is None else str(self.assigned_user_id),
            "rule_id": None if self.rule_id is None else str(self.rule_id),
            "strategy": self.strategy,
            "reason": self.reason,
            "reason_text": self.reason_text,
            "assigned_at": None if self.assigned_at is None else self.assigned_at.isoformat(),
            "next_assignment_at": (
                None if self.next_assignment_at is None else self.next_assignment_at.isoformat()
            ),
            "detail": self.detail,
        }


def _normalize_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def _lock_lead(session: Session, lead: Lead | uuid.UUID) -> Lead | None:
    lead_id = lead.id if isinstance(lead, Lead) else lead
    stmt = (
        select(Lead)
        .where(Lead.id == lead_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return session.execute(stmt).scalar_one_or_none()


def _add_log(
    session: Session,
    lead: Lead,
    *,
    action: str,
    reason: str,
    now: datetime,
    user_id: uuid.UUID | None = None,
    rule: SalesAssignmentRule | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    session.add(
        LeadOwnershipLog(
            org_id=lead.org_id,
            site_id=lead.site_id,
            lead_id=lead.id,
            user_id=user_id,
            action=action,
            reason=reason,
            rule_id=None if rule is None else rule.id,
            strategy=None if rule is None else rule.strategy,
            detail=detail or {},
            created_at=now,
            updated_at=now,
        )
    )


def _evaluate_members(
    session: Session,
    rule: SalesAssignmentRule,
    iam: IamDirectory,
    settings: Settings,
) -> tuple[list[uuid.UUID], dict[uuid.UUID, int], list[dict[str, Any]]]:
    member_ids = [uuid.UUID(str(value)) for value in (rule.member_user_ids or [])]
    if not member_ids:
        return [], {}, []
    members = iam.get_members(rule.org_id, member_ids)
    rows = session.execute(
        select(Lead.assigned_user_id, func.count(Lead.id))
        .where(
            Lead.org_id == rule.org_id,
            Lead.status == LeadStatus.ASSIGNED,
            Lead.deleted_at.is_(None),
            Lead.assigned_user_id.in_(member_ids),
        )
        .group_by(Lead.assigned_user_id)
    ).all()
    held: dict[uuid.UUID, int] = {user_id: int(count) for user_id, count in rows}
    eligible: list[uuid.UUID] = []
    evaluations: list[dict[str, Any]] = []
    for user_id in member_ids:
        member = members.get(user_id)
        current_held = held.get(user_id, 0)
        if member is None:
            reason = REASON_UNKNOWN_MEMBER
        elif member.status == STATUS_ON_LEAVE:
            reason = REASON_ON_LEAVE
        elif member.status == STATUS_DISABLED:
            reason = REASON_DISABLED
        elif member.status != STATUS_ACTIVE:
            reason = REASON_DISABLED
        else:
            limit = settings.default_max_holding if member.max_holding is None else member.max_holding
            reason = None if current_held < limit else REASON_HOLDING_LIMIT
        if reason is None:
            eligible.append(user_id)
        evaluations.append(
            {
                "user_id": str(user_id),
                "status": None if member is None else member.status,
                "held": current_held,
                "max_holding": None if member is None else member.max_holding,
                "eligible": reason is None,
                "reason": reason,
            }
        )
    return eligible, held, evaluations


def _pick_member(
    rule: SalesAssignmentRule,
    eligible: list[uuid.UUID],
    held: dict[uuid.UUID, int],
    redis: Redis,
    member_ids: list[uuid.UUID],
) -> uuid.UUID:
    if rule.strategy == STRATEGY_ROUND_ROBIN:
        slot = next_round_robin_slot(redis, rule.id)
        return eligible[slot % len(eligible)]
    if rule.strategy == STRATEGY_LEAST_HOLDING:
        order = {user_id: index for index, user_id in enumerate(member_ids)}
        return min(eligible, key=lambda user_id: (held.get(user_id, 0), order.get(user_id, 0)))
    if rule.strategy == STRATEGY_FIXED_USER:
        return eligible[0]
    raise ValueError(f"unsupported strategy: {rule.strategy}")


def assign_lead(
    session: Session,
    lead: Lead | uuid.UUID,
    *,
    iam: IamDirectory,
    redis: Redis,
    settings: Settings,
    now: datetime | None = None,
) -> AssignmentOutcome:
    """Assign one lead. The caller owns the session; the function commits."""
    current = _normalize_now(now)
    lead_row = _lock_lead(session, lead)
    if lead_row is None:
        raise LeadNotFoundError(f"lead not found: {lead}")
    if lead_row.deleted_at is not None:
        raise LeadDeletedError(f"lead is soft-deleted: {lead_row.id}")

    if lead_row.status == LeadStatus.ASSIGNED and lead_row.assigned_user_id is not None:
        return AssignmentOutcome(
            lead_id=lead_row.id,
            status=lead_row.status,
            assigned_user_id=lead_row.assigned_user_id,
            rule_id=lead_row.assignment_rule_id,
            strategy=lead_row.assignment_strategy,
            reason=REASON_ALREADY_ASSIGNED,
            reason_text="already assigned",
            assigned_at=lead_row.assigned_at,
        )
    if lead_row.status == LeadStatus.PUBLIC_SEA:
        return AssignmentOutcome(
            lead_id=lead_row.id,
            status=lead_row.status,
            assigned_user_id=None,
            rule_id=lead_row.assignment_rule_id,
            strategy=lead_row.assignment_strategy,
            reason=REASON_ALREADY_IN_POOL,
            reason_text=lead_row.pool_reason or REASON_ALREADY_IN_POOL,
        )

    rule = first_matching_rule(session, lead_row)
    if rule is None:
        reason_text = "rule=none;strategy=none;reason=no_rule_matched"
        lead_row.status = LeadStatus.PUBLIC_SEA
        lead_row.assignment_rule_id = None
        lead_row.assignment_strategy = None
        lead_row.pool_reason = REASON_NO_RULE
        lead_row.pooled_at = current
        lead_row.deferred_until = None
        lead_row.updated_at = current
        _add_log(
            session, lead_row, action=LogAction.TO_PUBLIC_SEA, reason=reason_text,
            now=current, detail={"reason": REASON_NO_RULE},
        )
        session.commit()
        return AssignmentOutcome(
            lead_id=lead_row.id, status=LeadStatus.PUBLIC_SEA, assigned_user_id=None,
            rule_id=None, strategy=None, reason=REASON_NO_RULE, reason_text=reason_text,
            detail={"reason": REASON_NO_RULE},
        )

    schedule = parse_work_hours(rule.work_hours, settings.default_timezone)
    if not is_open(schedule, current):
        next_start = next_window_start(schedule, current)
        reason_text = (
            f"rule={rule.id};strategy={rule.strategy};reason=outside_work_hours;"
            f"next={next_start.isoformat() if next_start else 'none'}"
        )
        already_deferred = (
            lead_row.status == LeadStatus.PENDING
            and lead_row.assignment_rule_id == rule.id
            and lead_row.deferred_until == next_start
        )
        lead_row.status = LeadStatus.PENDING
        lead_row.assignment_rule_id = rule.id
        lead_row.assignment_strategy = rule.strategy
        lead_row.deferred_until = next_start
        lead_row.updated_at = current
        if not already_deferred:
            _add_log(
                session, lead_row, action=LogAction.DEFER, reason=reason_text, now=current,
                rule=rule,
                detail={"reason": REASON_OUTSIDE_HOURS, "next_assignment_at": None if next_start is None else next_start.isoformat()},
            )
        session.commit()
        return AssignmentOutcome(
            lead_id=lead_row.id, status=LeadStatus.PENDING, assigned_user_id=None,
            rule_id=rule.id, strategy=rule.strategy, reason=REASON_OUTSIDE_HOURS,
            reason_text=reason_text, next_assignment_at=next_start,
            detail={"next_assignment_at": None if next_start is None else next_start.isoformat()},
        )

    member_ids = [uuid.UUID(str(value)) for value in (rule.member_user_ids or [])]
    with RedisDistributedLock(
        redis,
        assignment_lock_key(rule.org_id, rule.id),
        ttl_ms=settings.lock_ttl_ms,
        wait_ms=settings.lock_wait_ms,
        retry_ms=settings.lock_retry_ms,
    ):
        eligible, held, evaluations = _evaluate_members(session, rule, iam, settings)
        if not eligible:
            reasons = {item["reason"] for item in evaluations if item["reason"]}
            if not evaluations:
                primary = REASON_NO_MEMBERS
            elif reasons == {REASON_HOLDING_LIMIT}:
                primary = REASON_HOLDING_LIMIT
            else:
                primary = REASON_ALL_UNAVAILABLE
            reason_text = (
                f"rule={rule.id};strategy={rule.strategy};reason=all_members_unavailable;"
                f"detail={primary}"
            )
            lead_row.status = LeadStatus.PUBLIC_SEA
            lead_row.assigned_user_id = None
            lead_row.assigned_at = None
            lead_row.assignment_rule_id = rule.id
            lead_row.assignment_strategy = rule.strategy
            lead_row.pool_reason = REASON_ALL_UNAVAILABLE
            lead_row.pooled_at = current
            lead_row.deferred_until = None
            lead_row.updated_at = current
            _add_log(
                session, lead_row, action=LogAction.TO_PUBLIC_SEA, reason=reason_text,
                now=current, rule=rule,
                detail={"reason": REASON_ALL_UNAVAILABLE, "primary": primary, "members": evaluations},
            )
            session.commit()
            return AssignmentOutcome(
                lead_id=lead_row.id, status=LeadStatus.PUBLIC_SEA, assigned_user_id=None,
                rule_id=rule.id, strategy=rule.strategy, reason=REASON_ALL_UNAVAILABLE,
                reason_text=reason_text, detail={"primary": primary, "members": evaluations},
            )

        if rule.strategy == STRATEGY_FIXED_USER and member_ids and eligible[0] != member_ids[0]:
            reason_text = (
                f"rule={rule.id};strategy=fixed_user;reason=fixed_user_unavailable"
            )
            lead_row.status = LeadStatus.PUBLIC_SEA
            lead_row.assigned_user_id = None
            lead_row.assigned_at = None
            lead_row.assignment_rule_id = rule.id
            lead_row.assignment_strategy = rule.strategy
            lead_row.pool_reason = REASON_FIXED_UNAVAILABLE
            lead_row.pooled_at = current
            lead_row.deferred_until = None
            lead_row.updated_at = current
            _add_log(
                session, lead_row, action=LogAction.TO_PUBLIC_SEA, reason=reason_text,
                now=current, rule=rule,
                detail={"reason": REASON_FIXED_UNAVAILABLE, "members": evaluations},
            )
            session.commit()
            return AssignmentOutcome(
                lead_id=lead_row.id, status=LeadStatus.PUBLIC_SEA, assigned_user_id=None,
                rule_id=rule.id, strategy=rule.strategy, reason=REASON_FIXED_UNAVAILABLE,
                reason_text=reason_text, detail={"members": evaluations},
            )

        selected = _pick_member(rule, eligible, held, redis, member_ids)
        reason_text = f"rule={rule.id};strategy={rule.strategy}"
        lead_row.status = LeadStatus.ASSIGNED
        lead_row.assigned_user_id = selected
        lead_row.assigned_at = current
        lead_row.assignment_rule_id = rule.id
        lead_row.assignment_strategy = rule.strategy
        lead_row.pool_reason = None
        lead_row.pooled_at = None
        lead_row.deferred_until = None
        lead_row.updated_at = current
        _add_log(
            session, lead_row, action=LogAction.ASSIGN, reason=reason_text, now=current,
            user_id=selected, rule=rule,
            detail={"held_before": held.get(selected, 0), "eligible": [str(item) for item in eligible], "members": evaluations},
        )
        session.commit()
        return AssignmentOutcome(
            lead_id=lead_row.id, status=LeadStatus.ASSIGNED, assigned_user_id=selected,
            rule_id=rule.id, strategy=rule.strategy, reason="assigned",
            reason_text=reason_text, assigned_at=current,
            detail={"held_before": held.get(selected, 0), "eligible": [str(item) for item in eligible]},
        )


def dispatch_due_leads(
    session: Session,
    *,
    iam: IamDirectory,
    redis: Redis,
    settings: Settings,
    now: datetime | None = None,
    limit: int = 500,
) -> list[AssignmentOutcome]:
    """Run deferred leads whose next work window has started (idempotent)."""
    current = _normalize_now(now)
    stmt = (
        select(Lead.id)
        .where(
            Lead.status == LeadStatus.PENDING,
            Lead.deleted_at.is_(None),
            or_(Lead.deferred_until.is_(None), Lead.deferred_until <= current),
        )
        .order_by(Lead.created_at.asc(), Lead.id.asc())
        .limit(limit)
    )
    lead_ids = list(session.execute(stmt).scalars())
    return [
        assign_lead(session, lead_id, iam=iam, redis=redis, settings=settings, now=current)
        for lead_id in lead_ids
    ]

