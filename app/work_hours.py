"""Work-hour parsing and frozen-clock friendly boundary evaluation.

Rules may store work_hours as:
  null                                  -> always open
  "09:00-19:00"                          -> daily window
  {"timezone": "Asia/Shanghai", "days": [1,2,3,4,5],
   "windows": ["09:00-12:00", "13:00-19:00"]}
Windows are half-open [start, end); windows must not cross midnight.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class WorkWindow:
    start: time
    end: time


@dataclass(frozen=True)
class WorkSchedule:
    timezone: str
    days: tuple[int, ...]
    windows: tuple[WorkWindow, ...]


def _parse_clock(raw: str) -> time:
    value = raw.strip()
    if not value:
        raise ValueError("empty clock value in work_hours")
    parsed = time.fromisoformat(value)
    return parsed.replace(tzinfo=None)


def parse_work_hours(spec, default_timezone: str) -> WorkSchedule | None:
    if spec is None:
        return None
    if isinstance(spec, str):
        if not spec.strip():
            return None
        spec = {"windows": [spec]}
    if not isinstance(spec, dict):
        raise ValueError("work_hours must be null, a string or an object")
    tz_name = str(spec.get("timezone") or default_timezone)
    ZoneInfo(tz_name)  # fail fast on unknown zone
    raw_days = spec.get("days") or list(range(1, 8))
    days = tuple(sorted({int(day) for day in raw_days}))
    if not days or any(day < 1 or day > 7 for day in days):
        raise ValueError("work_hours.days must be ISO weekdays 1..7")
    raw_windows = spec.get("windows") or []
    if isinstance(raw_windows, str):
        raw_windows = [raw_windows]
    windows: list[WorkWindow] = []
    for raw in raw_windows:
        start_text, sep, end_text = str(raw).partition("-")
        if not sep:
            raise ValueError("work_hours window must look like HH:MM-HH:MM")
        start, end = _parse_clock(start_text), _parse_clock(end_text)
        if start >= end:
            raise ValueError("work_hours window must not cross midnight")
        windows.append(WorkWindow(start=start, end=end))
    if not windows:
        raise ValueError("work_hours.windows must contain at least one window")
    windows.sort(key=lambda window: window.start)
    return WorkSchedule(timezone=tz_name, days=days, windows=tuple(windows))


def _local(now: datetime, schedule: WorkSchedule) -> datetime:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(ZoneInfo(schedule.timezone))


def is_open(schedule: WorkSchedule | None, now: datetime) -> bool:
    if schedule is None:
        return True
    local = _local(now, schedule)
    if local.isoweekday() not in schedule.days:
        return False
    clock = local.time().replace(tzinfo=None)
    return any(window.start <= clock < window.end for window in schedule.windows)


def next_window_start(schedule: WorkSchedule | None, now: datetime) -> datetime | None:
    if schedule is None:
        return None
    local = _local(now, schedule)
    if is_open(schedule, now):
        return now
    zone = ZoneInfo(schedule.timezone)
    for offset in range(0, 15):
        day: date = local.date() + timedelta(days=offset)
        if day.isoweekday() not in schedule.days:
            continue
        for window in schedule.windows:
            candidate = datetime.combine(day, window.start, tzinfo=zone)
            if candidate > local:
                return candidate.astimezone(local.tzinfo)
    return None

