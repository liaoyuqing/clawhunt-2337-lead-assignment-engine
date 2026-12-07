"""AC4: frozen-clock tests for work-hour deferral and the next-window dispatch."""
from __future__ import annotations

import uuid
from datetime import datetime

from app.engine import dispatch_due_leads
from app.models import LeadStatus
from tests.support import TZ, assign, logs_for, make_lead, make_rule

WEEKDAY_HOURS = {
    "timezone": "Asia/Shanghai",
    "days": [1, 2, 3, 4, 5],
    "windows": ["09:00-19:00"],
}


def test_night_lead_is_deferred_then_assigned_at_0900(db, redis_client, iam, settings):
    member = uuid.uuid4()
    iam.add(member)
    rule = make_rule(db, strategy="fixed_user", members=[member], work_hours=WEEKDAY_HOURS)
    lead = make_lead(db, lead_no="L-WH-NIGHT")
    night = datetime(2026, 12, 8, 2, 0, tzinfo=TZ)

    deferred = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings, now=night)

    assert deferred.status == LeadStatus.PENDING
    assert deferred.assigned_user_id is None
    assert deferred.next_assignment_at == datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    assert [log.action for log in logs_for(db, lead.id)] == ["defer"]
    assert "reason=outside_work_hours" in logs_for(db, lead.id)[0].reason
    assert lead.assigned_user_id is None

    early = dispatch_due_leads(
        db, iam=iam, redis=redis_client, settings=settings,
        now=datetime(2026, 12, 8, 8, 59, tzinfo=TZ),
    )
    assert early == []
    db.refresh(lead)
    assert lead.status == LeadStatus.PENDING

    outcomes = dispatch_due_leads(
        db, iam=iam, redis=redis_client, settings=settings,
        now=datetime(2026, 12, 8, 9, 0, tzinfo=TZ),
    )
    assert len(outcomes) == 1
    assert outcomes[0].assigned_user_id == member
    db.refresh(lead)
    assert lead.status == LeadStatus.ASSIGNED
    assert lead.assigned_at == datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    assign_log = logs_for(db, lead.id, "assign")[-1]
    assert assign_log.created_at == datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    assert assign_log.reason == f"rule={rule.id};strategy=fixed_user"


def test_inside_hours_assigns_immediately(db, redis_client, iam, settings):
    member = uuid.uuid4()
    iam.add(member)
    make_rule(db, strategy="fixed_user", members=[member], work_hours=WEEKDAY_HOURS)
    open_lead = make_lead(db, lead_no="L-WH-OPEN")
    closing_lead = make_lead(db, lead_no="L-WH-CLOSE")
    at_nine = datetime(2026, 12, 8, 9, 0, tzinfo=TZ)
    at_1900 = datetime(2026, 12, 8, 19, 0, tzinfo=TZ)

    opened = assign(db, open_lead, iam=iam, redis_client=redis_client, settings=settings, now=at_nine)
    closed = assign(db, closing_lead, iam=iam, redis_client=redis_client, settings=settings, now=at_1900)

    assert opened.status == LeadStatus.ASSIGNED
    assert closed.status == LeadStatus.PENDING
    assert closed.next_assignment_at == datetime(2026, 12, 9, 9, 0, tzinfo=TZ)


def test_weekend_lead_waits_for_monday_window(db, redis_client, iam, settings):
    member = uuid.uuid4()
    iam.add(member)
    make_rule(db, strategy="fixed_user", members=[member], work_hours=WEEKDAY_HOURS)
    lead = make_lead(db, lead_no="L-WH-FRI")
    friday_evening = datetime(2026, 12, 11, 20, 0, tzinfo=TZ)

    deferred = assign(db, lead, iam=iam, redis_client=redis_client, settings=settings, now=friday_evening)

    assert deferred.status == LeadStatus.PENDING
    assert deferred.next_assignment_at == datetime(2026, 12, 14, 9, 0, tzinfo=TZ)
    assert dispatch_due_leads(
        db, iam=iam, redis=redis_client, settings=settings,
        now=datetime(2026, 12, 12, 10, 0, tzinfo=TZ),
    ) == []

    outcomes = dispatch_due_leads(
        db, iam=iam, redis=redis_client, settings=settings,
        now=datetime(2026, 12, 14, 9, 0, tzinfo=TZ),
    )
    assert len(outcomes) == 1
    assert outcomes[0].assigned_user_id == member


def test_lunch_break_is_outside_the_window(db, redis_client, iam, settings):
    member = uuid.uuid4()
    iam.add(member)
    hours = {
        "timezone": "Asia/Shanghai",
        "days": [1, 2, 3, 4, 5],
        "windows": ["09:00-12:00", "13:00-19:00"],
    }
    make_rule(db, strategy="fixed_user", members=[member], work_hours=hours)
    before_lunch = make_lead(db, lead_no="L-WH-1159")
    during_lunch = make_lead(db, lead_no="L-WH-1230")

    first = assign(
        db, before_lunch, iam=iam, redis_client=redis_client, settings=settings,
        now=datetime(2026, 12, 8, 11, 59, tzinfo=TZ),
    )
    second = assign(
        db, during_lunch, iam=iam, redis_client=redis_client, settings=settings,
        now=datetime(2026, 12, 8, 12, 30, tzinfo=TZ),
    )

    assert first.status == LeadStatus.ASSIGNED
    assert second.status == LeadStatus.PENDING
    assert second.next_assignment_at == datetime(2026, 12, 8, 13, 0, tzinfo=TZ)

