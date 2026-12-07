"""Rule selection: first enabled rule (priority asc, id asc) whose conditions match."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Lead, SalesAssignmentRule


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _allowed(conditions: dict, key: str) -> set[str] | None:
    value = conditions.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    cleaned = {_text(item) for item in value if _text(item)}
    return cleaned or None


def _seat_bounds(conditions: dict) -> tuple[int | None, int | None]:
    value = conditions.get("intent_seats")
    if value is None:
        return None, None
    if isinstance(value, dict):
        low = value.get("min")
        high = value.get("max")
        return (None if low is None else int(low)), (None if high is None else int(high))
    if isinstance(value, (list, tuple)) and len(value) == 2:
        low, high = value
        return (None if low is None else int(low)), (None if high is None else int(high))
    raise ValueError("conditions.intent_seats must be an object with min/max")


def rule_matches(rule: SalesAssignmentRule, lead: Lead) -> bool:
    conditions = rule.conditions or {}
    if rule.site_id is not None and rule.site_id != lead.site_id:
        return False
    site_id = conditions.get("site_id")
    if site_id and _text(site_id) != _text(lead.site_id):
        return False
    channels = _allowed(conditions, "source_channels")
    if channels and _text(lead.source_channel) not in channels:
        return False
    industries = _allowed(conditions, "industries")
    if industries and _text(lead.industry) not in industries:
        return False
    space_types = _allowed(conditions, "intent_space_types")
    if space_types and _text(lead.intent_space_type) not in space_types:
        return False
    low, high = _seat_bounds(conditions)
    if low is not None and lead.intent_seats < low:
        return False
    if high is not None and lead.intent_seats > high:
        return False
    return True


def first_matching_rule(session: Session, lead: Lead) -> SalesAssignmentRule | None:
    stmt = (
        select(SalesAssignmentRule)
        .where(
            SalesAssignmentRule.org_id == lead.org_id,
            SalesAssignmentRule.enabled.is_(True),
            SalesAssignmentRule.deleted_at.is_(None),
        )
        .order_by(SalesAssignmentRule.priority.asc(), SalesAssignmentRule.id.asc())
    )
    for rule in session.execute(stmt).scalars():
        if rule_matches(rule, lead):
            return rule
    return None


def as_uuid(value: Any) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))

