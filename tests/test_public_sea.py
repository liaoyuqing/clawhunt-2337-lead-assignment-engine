"""AC3: exhausted / unavailable members push the lead to the public sea with a reason."""
from __future__ import annotations

import uuid

from app.models import LeadStatus
from tests.support import assign, logs_for, make_lead, make_rule, seed_held_lead


def test_all_members_at_holding_limit_goes_to_public_sea(db, redis_client, iam, settings):
    first, second = uuid.uuid4(), uuid.uuid4()
    iam.add(first, max_holding=1)
    iam.add(second, max_holding=1)
    seed_held_lead(db, lead_no="L-POOL-SEED-1", user_id=first)
    seed_held_lead(db, lead_no="L-POOL-SEED-2", user_id=second)
    rule = make_rule(db, strategy="round_robin", members=[first, second])
    lead = make_lead(db, lead_no="L-POOL-1")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.status == LeadStatus.PUBLIC_SEA
    assert outcome.assigned_user_id is None
    assert outcome.reason == "all_members_unavailable"
    log = logs_for(db, lead.id)[-1]
    assert log.action == "to_public_sea"
    assert log.reason == (
        f"rule={rule.id};strategy=round_robin;reason=all_members_unavailable;detail=holding_limit"
    )
    assert log.detail["primary"] == "holding_limit"
    assert {member["reason"] for member in log.detail["members"]} == {"holding_limit"}
    assert lead.status == LeadStatus.PUBLIC_SEA
    assert lead.pool_reason == "all_members_unavailable"
    assert lead.pooled_at is not None


def test_mixed_unavailability_reports_each_member_reason(db, redis_client, iam, settings):
    on_leave, at_limit = uuid.uuid4(), uuid.uuid4()
    iam.add(on_leave, status="on_leave")
    iam.add(at_limit, max_holding=1)
    seed_held_lead(db, lead_no="L-MIX-SEED", user_id=at_limit)
    make_rule(db, strategy="least_holding", members=[on_leave, at_limit])
    lead = make_lead(db, lead_no="L-MIX")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.status == LeadStatus.PUBLIC_SEA
    log = logs_for(db, lead.id)[-1]
    assert "reason=all_members_unavailable" in log.reason
    reasons = {member["user_id"]: member["reason"] for member in log.detail["members"]}
    assert reasons[str(on_leave)] == "on_leave"
    assert reasons[str(at_limit)] == "holding_limit"


def test_rule_without_members_goes_to_public_sea(db, redis_client, iam, settings):
    make_rule(db, strategy="round_robin", members=[])
    lead = make_lead(db, lead_no="L-EMPTY-MEMBERS")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.status == LeadStatus.PUBLIC_SEA
    log = logs_for(db, lead.id)[-1]
    assert "reason=all_members_unavailable" in log.reason
    assert log.detail["primary"] == "no_members_configured"

