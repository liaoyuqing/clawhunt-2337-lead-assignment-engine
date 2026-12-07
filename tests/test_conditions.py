"""AC1 supporting: priority order, condition matching, soft-deleted/disabled rules."""
from __future__ import annotations

import uuid
from datetime import datetime

from app.models import LeadStatus
from tests.support import OTHER_SITE_ID, SITE_ID, TZ, assign, logs_for, make_lead, make_rule


def test_lowest_priority_number_wins(db, redis_client, iam, settings):
    high, low = uuid.uuid4(), uuid.uuid4()
    iam.add(high)
    iam.add(low)
    make_rule(db, strategy="fixed_user", members=[high], priority=20, name="fallback")
    make_rule(db, strategy="fixed_user", members=[low], priority=5, name="specific")
    lead = make_lead(db, lead_no="L-PRIO")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.assigned_user_id == low
    assert outcome.detail is not None


def test_condition_lists_and_seat_range_must_all_match(db, redis_client, iam, settings):
    matched, wrong_channel, wrong_seats = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for member in (matched, wrong_channel, wrong_seats):
        iam.add(member)
    make_rule(
        db, strategy="fixed_user", members=[matched], priority=10,
        conditions={
            "site_id": str(SITE_ID),
            "source_channels": ["webinar", "official_site"],
            "industries": ["manufacturing"],
            "intent_space_types": ["private_office"],
            "intent_seats": {"min": 2, "max": 6},
        },
    )
    make_rule(
        db, strategy="fixed_user", members=[wrong_channel], priority=20,
        conditions={"source_channels": ["referral"]},
    )
    make_rule(
        db, strategy="fixed_user", members=[wrong_seats], priority=20,
        conditions={"intent_seats": {"min": 10, "max": 20}},
    )
    matching = make_lead(db, lead_no="L-COND-OK", intent_seats=4)
    seat_overflow = make_lead(db, lead_no="L-COND-SEATS", intent_seats=8)

    first = assign(db, matching, iam=iam, redis_client=redis_client, settings=settings)
    second = assign(db, seat_overflow, iam=iam, redis_client=redis_client, settings=settings)

    assert first.assigned_user_id == matched
    assert second.status == LeadStatus.PUBLIC_SEA
    assert second.reason == "no_rule_matched"


def test_disabled_and_soft_deleted_rules_are_skipped(db, redis_client, iam, settings):
    disabled_member, deleted_member, live_member = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for member in (disabled_member, deleted_member, live_member):
        iam.add(member)
    make_rule(db, strategy="fixed_user", members=[disabled_member], priority=1, enabled=False)
    deleted_rule = make_rule(db, strategy="fixed_user", members=[deleted_member], priority=2)
    deleted_rule.deleted_at = datetime(2026, 12, 1, 0, 0, tzinfo=TZ)
    db.commit()
    make_rule(db, strategy="fixed_user", members=[live_member], priority=3)
    lead = make_lead(db, lead_no="L-RULE-SKIP")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.assigned_user_id == live_member


def test_rule_conditions_site_scope_mismatch_is_skipped(db, redis_client, iam, settings):
    site_member, other_member = uuid.uuid4(), uuid.uuid4()
    iam.add(site_member)
    iam.add(other_member)
    make_rule(db, strategy="fixed_user", members=[site_member], priority=1, site_id=OTHER_SITE_ID)
    make_rule(db, strategy="fixed_user", members=[other_member], priority=2)
    lead = make_lead(db, lead_no="L-SITE", site_id=SITE_ID)

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.assigned_user_id == other_member


def test_no_rule_match_moves_lead_to_public_sea(db, redis_client, iam, settings):
    rule = make_rule(
        db, strategy="fixed_user", members=[uuid.uuid4()], priority=1,
        conditions={"source_channels": ["referral"]},
    )
    lead = make_lead(db, lead_no="L-NO-RULE", source_channel="official_site")

    outcome = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings)

    assert outcome.status == LeadStatus.PUBLIC_SEA
    assert outcome.reason == "no_rule_matched"
    assert lead.pool_reason == "no_rule_matched"
    log = logs_for(db, lead.id)[0]
    assert log.action == "to_public_sea"
    assert log.reason == "rule=none;strategy=none;reason=no_rule_matched"

