"""AC2: 20 leads, 4 members, round-robin cursor guarded by a Redis lock."""
from __future__ import annotations

import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app.engine import assign_lead
from app.models import Lead, LeadOwnershipLog, LeadStatus
from tests.support import FROZEN_NOON, ORG_ID, assignment_counts, make_lead, make_rule


def _lead_ids(db, prefix: str, count: int) -> list[uuid.UUID]:
    return [make_lead(db, lead_no=f"{prefix}-{index:03d}").id for index in range(count)]


def test_twenty_leads_four_members_round_robin_is_exactly_five_each(
    session_factory, redis_client, iam, settings
):
    members = [uuid.uuid4() for _ in range(4)]
    for member in members:
        iam.add(member, max_holding=100)
    with session_factory() as setup:
        rule = make_rule(setup, strategy="round_robin", members=members)
        lead_ids = _lead_ids(setup, "L-CONC-RR", 20)

    def work(lead_id: uuid.UUID) -> uuid.UUID | None:
        with session_factory() as session:
            outcome = assign_lead(
                session, lead_id, iam=iam, redis=redis_client, settings=settings,
                now=FROZEN_NOON,
            )
            return outcome.assigned_user_id

    with ThreadPoolExecutor(max_workers=20) as pool:
        assigned = list(pool.map(work, lead_ids))

    assert Counter(assigned) == Counter({member: 5 for member in members})
    assert int(redis_client.get(f"sales:assignment:rr:{rule.id}")) == 20

    with session_factory() as check:
        assert assignment_counts(check) == {member: 5 for member in members}
        assign_logs = check.execute(
            select(func.count(LeadOwnershipLog.id)).where(LeadOwnershipLog.action == "assign")
        ).scalar_one()
        assert assign_logs == 20
        distinct_leads = check.execute(
            select(func.count(func.distinct(LeadOwnershipLog.lead_id))).where(
                LeadOwnershipLog.action == "assign"
            )
        ).scalar_one()
        assert distinct_leads == 20
        assigned_leads = check.execute(
            select(func.count(Lead.id)).where(Lead.status == LeadStatus.ASSIGNED)
        ).scalar_one()
        assert assigned_leads == 20


def test_concurrent_least_holding_stays_balanced(
    session_factory, redis_client, iam, settings
):
    first, second = uuid.uuid4(), uuid.uuid4()
    iam.add(first, max_holding=100)
    iam.add(second, max_holding=100)
    with session_factory() as setup:
        make_rule(setup, strategy="least_holding", members=[first, second])
        lead_ids = _lead_ids(setup, "L-CONC-LH", 10)

    def work(lead_id: uuid.UUID) -> uuid.UUID | None:
        with session_factory() as session:
            return assign_lead(
                session, lead_id, iam=iam, redis=redis_client, settings=settings,
                now=FROZEN_NOON,
            ).assigned_user_id

    with ThreadPoolExecutor(max_workers=10) as pool:
        assigned = list(pool.map(work, lead_ids))

    assert Counter(assigned) == Counter({first: 5, second: 5})


def test_concurrent_assignments_of_one_lead_create_single_owner(
    session_factory, redis_client, iam, settings
):
    member = uuid.uuid4()
    iam.add(member, max_holding=100)
    with session_factory() as setup:
        make_rule(setup, strategy="round_robin", members=[member])
        lead_id = _lead_ids(setup, "L-CONC-SAME", 1)[0]

    def work(_: int) -> str:
        with session_factory() as session:
            return assign_lead(
                session, lead_id, iam=iam, redis=redis_client, settings=settings,
                now=FROZEN_NOON,
            ).reason

    with ThreadPoolExecutor(max_workers=8) as pool:
        reasons = list(pool.map(work, range(8)))

    assert reasons.count("assigned") == 1
    assert reasons.count("already_assigned") == 7
    with session_factory() as check:
        assign_logs = check.execute(
            select(func.count(LeadOwnershipLog.id)).where(
                LeadOwnershipLog.lead_id == lead_id, LeadOwnershipLog.action == "assign"
            )
        ).scalar_one()
        assert assign_logs == 1

