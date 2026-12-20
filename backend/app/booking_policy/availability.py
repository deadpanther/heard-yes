"""Pure policy availability; all intervals are naive clinic wall-clock minutes."""
from datetime import date, datetime, time, timedelta

from app.booking_policy.models import BookingPolicy, Window
from app.core.availability import WEEKDAYS
from app.ehr.models import Slot


def policy_slots(policy: BookingPolicy, provider_id: str, day: date,
                 booked: list[tuple[datetime, datetime]]) -> list[Slot]:
    windows: list[Window] = [w for w in policy.weekly_windows if w.day == WEEKDAYS[day.weekday()]]
    time_off = []
    for rule in policy.exceptions:
        if rule.date != day.isoformat():
            continue
        if rule.kind == 'closed':
            return []
        if rule.kind == 'hours':
            windows = list(rule.windows)
        if rule.kind == 'time_off':
            time_off.append((datetime.combine(day, time.fromisoformat(rule.start)),
                             datetime.combine(day, time.fromisoformat(rule.end))))
    before = timedelta(minutes=policy.buffer_before_minutes)
    after = timedelta(minutes=policy.buffer_after_minutes)
    step = timedelta(minutes=policy.duration_minutes)
    busy = [(start - before, end + after) for start, end in booked] + time_off
    slots = []
    for window in sorted(windows, key=lambda w: w.start):
        start = datetime.combine(day, time.fromisoformat(window.start)) + before
        end = datetime.combine(day, time.fromisoformat(window.end))
        while start + step + after <= end:
            occupied_start, occupied_end = start - before, start + step + after
            if not any(b0 < occupied_end and occupied_start < b1 for b0, b1 in busy):
                slots.append(Slot(provider_id, start, start + step, window.location))
            start += step
    return slots
