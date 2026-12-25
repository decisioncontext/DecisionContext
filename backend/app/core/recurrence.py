"""Dates of repeating meetings.

A series keeps its wall-clock time in the meeting's own timezone, so a 9:00 meeting stays at 9:00
when the clocks change.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

STEP_DAYS = {"daily": 1, "weekdays": 1, "weekly": 7, "biweekly": 14}


def zone(name: str | None) -> tzinfo:
    try:
        return ZoneInfo(name or "UTC")
    except Exception:  # unknown or malformed name
        return timezone.utc


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _dates(first: date, rule: str, not_before: date) -> Iterator[date]:
    if rule == "monthly":
        months = max(0, (not_before.year - first.year) * 12 + not_before.month - first.month - 1)
        while True:
            y, m = divmod(first.month - 1 + months, 12)
            months += 1
            try:
                yield first.replace(year=first.year + y, month=m + 1)
            except ValueError:  # no 31st in this month: skipped, as calendar apps do
                continue
    step = STEP_DAYS[rule]
    day = first + timedelta(days=max(0, (not_before - first).days // step) * step)
    while True:
        if rule != "weekdays" or day.weekday() < 5 or day == first:
            yield day
        day += timedelta(days=step)


def occurrences(
    starts_at: datetime, ends_at: datetime, tz_name: str | None, rule: str, lo: datetime, hi: datetime
) -> list[tuple[datetime, datetime]]:
    """Every (start, end) in UTC that overlaps the period from `lo` to `hi`."""
    start, end = _utc(starts_at), _utc(ends_at)
    lo, hi = _utc(lo), _utc(hi)
    if rule not in STEP_DAYS and rule != "monthly":
        return [(start, end)] if start < hi and end > lo else []
    length = end - start
    local = start.astimezone(zone(tz_name))
    out: list[tuple[datetime, datetime]] = []
    for day in _dates(local.date(), rule, (lo - length).astimezone(local.tzinfo).date() - timedelta(days=1)):
        s = datetime.combine(day, local.time(), tzinfo=local.tzinfo).astimezone(timezone.utc)
        if s >= hi:
            return out
        if s + length > lo:
            out.append((s, s + length))
    return out


def next_occurrence(
    starts_at: datetime, ends_at: datetime, tz_name: str | None, rule: str, now: datetime
) -> tuple[datetime, datetime]:
    """The one in progress or coming up. A one-time meeting is always its own."""
    start, end = _utc(starts_at), _utc(ends_at)
    # Eight months covers a monthly meeting on the 31st.
    found = occurrences(start, end, tz_name, rule, now, max(_utc(now), start) + timedelta(days=240))
    return found[0] if found else (start, end)
