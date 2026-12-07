"""Replay / idempotency: repeated calls and a reset cursor produce the same result."""
from __future__ import annotations

import uuid

from app.models import LeadStatus
from tests.support import assign, logs_for, make_lead, make_rule


def test_assigning_an_assigned_lead_is_idempotent(db, redis_client, iam, settings):
    first, second = uuid.uuid4(), uuid.uuid4()
    iam.add(first, max_holding=100)
    iam.add(second, max_holding=100)
    rule = make_rule(db, strategy="round_robin", members=[first, second])
    lead = make_lead(db, lead_no="L-IDEMPOTENT")

    original = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)
    replay = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert original.assigned_user_id == first
    assert replay.assigned_user_id == first
    assert replay.reason == "already_assigned"
    assert len(logs_for(db, lead.id, "assign")) == 1
    assert int(redis_client.get(f"sales:assignment:rr:{rule.id}")) == 1


def test_round_robin_replays_from_the_same_cursor(db, redis_client, iam, settings):
    first, second = uuid.uuid4(), uuid.uuid4()
    iam.add(first, max_holding=100)
    iam.add(second, max_holding=100)
    rule = make_rule(db, strategy="round_robin", members=[first, second])

    sequence_one = [
        assign(db, lead, iam=iam, redis_client=redis_client, settings=settings).assigned_user_id
        for lead in (make_lead(db, lead_no=f"L-REPLAY-A-{index}") for index in range(4))
    ]
    assert sequence_one == [first, second, first, second]

    redis_client.delete(f"sales:assignment:rr:{rule.id}")
    sequence_two = [
        assign(db, lead, iam=iam, redis_client=redis_client, settings=settings).assigned_user_id
        for lead in (make_lead(db, lead_no=f"L-REPLAY-B-{index}") for index in range(4))
    ]
    assert sequence_two == [first, second, first, second]


def test_equal_priority_rules_break_ties_by_rule_id(db, redis_client, iam, settings):
    first_member, second_member = uuid.uuid4(), uuid.uuid4()
    iam.add(first_member)
    iam.add(second_member)
    first_rule = make_rule(db, strategy="fixed_user", members=[first_member], priority=7, name="a")
    second_rule = make_rule(db, strategy="fixed_user", members=[second_member], priority=7, name="b")
    winner = min(first_rule.id, second_rule.id)
    lead = make_lead(db, lead_no="L-TIE-BREAK")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.rule_id == winner


def test_public_sea_lead_is_not_reassigned_on_replay(db, redis_client, iam, settings):
    make_rule(db, strategy="fixed_user", members=[uuid.uuid4()], conditions={"source_channels": ["referral"]})
    lead = make_lead(db, lead_no="L-POOL-REPLAY", source_channel="official_site")

    first = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)
    replay = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert first.status == LeadStatus.PUBLIC_SEA
    assert replay.reason == "already_in_public_sea"
    assert len(logs_for(db, lead.id)) == 1

