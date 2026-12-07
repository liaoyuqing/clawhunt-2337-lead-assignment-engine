"""AC1: the three strategies behave as specified."""
from __future__ import annotations

import uuid
from collections import Counter

from sqlalchemy import select

from app.models import LeadOwnershipLog, LeadStatus
from tests.support import ORG_ID, assign, logs_for, make_lead, make_rule, seed_held_lead


def test_round_robin_cycles_members_in_rule_order(db, redis_client, iam, settings):
    members = [uuid.uuid4() for _ in range(3)]
    for member in members:
        iam.add(member, max_holding=100)
    rule = make_rule(db, strategy="round_robin", members=members)
    leads = [make_lead(db, lead_no=f"L-RR-{index:03d}") for index in range(6)]

    assigned = [assign(db, lead, iam=iam, redis_client=redis_client, settings=settings).assigned_user_id for lead in leads]

    assert assigned == members + members
    assert Counter(assigned) == Counter({member: 2 for member in members})
    assert int(redis_client.get(f"sales:assignment:rr:{rule.id}")) == 6
    logs = list(db.execute(select(LeadOwnershipLog).where(LeadOwnershipLog.action == "assign")).scalars())
    assert len(logs) == 6
    assert all(log.reason == f"rule={rule.id};strategy=round_robin" for log in logs)


def test_round_robin_skips_members_on_leave_or_disabled(db, redis_client, iam, settings):
    first, on_leave, disabled, last = [uuid.uuid4() for _ in range(4)]
    iam.add(first)
    iam.add(on_leave, status="on_leave")
    iam.add(disabled, status="disabled")
    iam.add(last)
    make_rule(db, strategy="round_robin", members=[first, on_leave, disabled, last])
    leads = [make_lead(db, lead_no=f"L-SKIP-{index}") for index in range(4)]

    assigned = [assign(db, lead, iam=iam, redis_client=redis_client, settings=settings).assigned_user_id for lead in leads]

    assert assigned == [first, last, first, last]
    assert Counter(assigned) == Counter({first: 2, last: 2})


def test_least_holding_picks_member_with_fewest_leads(db, redis_client, iam, settings):
    first, second, third = [uuid.uuid4() for _ in range(3)]
    for member in (first, second, third):
        iam.add(member, max_holding=100)
    seed_held_lead(db, lead_no="L-HOLD-1", user_id=first)
    seed_held_lead(db, lead_no="L-HOLD-2", user_id=first)
    seed_held_lead(db, lead_no="L-HOLD-3", user_id=second)
    make_rule(db, strategy="least_holding", members=[first, second, third])
    leads = [make_lead(db, lead_no=f"L-LH-{index}") for index in range(4)]

    assigned = [assign(db, lead, iam=iam, redis_client=redis_client, settings=settings).assigned_user_id for lead in leads]

    assert assigned == [third, second, third, first]


def test_fixed_user_always_assigns_first_listed_member(db, redis_client, iam, settings):
    first, second = [uuid.uuid4() for _ in range(2)]
    iam.add(first, max_holding=100)
    iam.add(second, max_holding=100)
    make_rule(db, strategy="fixed_user", members=[first, second])
    seed_held_lead(db, lead_no="L-FIX-SEED-1", user_id=first)
    seed_held_lead(db, lead_no="L-FIX-SEED-2", user_id=first)
    leads = [make_lead(db, lead_no=f"L-FIX-{index}") for index in range(3)]

    assigned = [assign(db, lead, iam=iam, redis_client=redis_client, settings=settings).assigned_user_id for lead in leads]

    assert assigned == [first, first, first]


def test_fixed_user_unavailable_goes_to_public_sea(db, redis_client, iam, settings):
    fixed, backup = [uuid.uuid4() for _ in range(2)]
    iam.add(fixed, status="disabled")
    iam.add(backup)
    make_rule(db, strategy="fixed_user", members=[fixed, backup])
    lead = make_lead(db, lead_no="L-FIX-DOWN")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.status == LeadStatus.PUBLIC_SEA
    assert outcome.assigned_user_id is None
    log = logs_for(db, lead.id)[-1]
    assert log.action == "to_public_sea"
    assert log.reason.endswith("reason=fixed_user_unavailable")

