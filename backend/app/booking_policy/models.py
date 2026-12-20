"""Minute-only clinic-clock rules for the source's one service per provider."""
import re
from collections import defaultdict
from datetime import date
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Weekday = Literal['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']


class Rule(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)


def minute(value: str) -> int:
    if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value):
        raise ValueError('Use minute-only clinic time HH:MM without an offset.')
    return int(value[:2]) * 60 + int(value[3:])


class Interval(Rule):
    start: str
    end: str

    @model_validator(mode='after')
    def ordered(self) -> Self:
        if minute(self.start) >= minute(self.end):
            raise ValueError('Intervals must end after they start on the same day.')
        return self


class Window(Interval):
    location: str = Field(min_length=1, max_length=200)


class WeeklyWindow(Window):
    day: Weekday


class DatedRule(Rule):
    date: str

    @field_validator('date')
    @classmethod
    def calendar_date(cls, value: str) -> str:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
            raise ValueError('Use a calendar date YYYY-MM-DD.')
        date.fromisoformat(value)
        return value


class ClosedDay(DatedRule):
    kind: Literal['closed']


class SpecialHours(DatedRule):
    kind: Literal['hours']
    windows: tuple[Window, ...] = Field(min_length=1, max_length=24)

    @field_validator('windows', mode='before')
    @classmethod
    def immutable_windows(cls, value):
        return tuple(value) if isinstance(value, list) else value


class TimeOff(DatedRule, Interval):
    kind: Literal['time_off']


ExceptionRule = Annotated[ClosedDay | SpecialHours | TimeOff, Field(discriminator='kind')]


def _no_overlap(intervals: list[Interval]) -> None:
    ordered = sorted(intervals, key=lambda item: item.start)
    if any(left.end > right.start for left, right in zip(ordered, ordered[1:])):
        raise ValueError('Duplicate or overlapping intervals are not allowed, including across locations.')


class BookingPolicy(Rule):
    timezone: str = Field(min_length=1, max_length=100)
    duration_minutes: int = Field(ge=1, le=480)
    buffer_before_minutes: int = Field(ge=0, le=240)
    buffer_after_minutes: int = Field(ge=0, le=240)
    weekly_windows: tuple[WeeklyWindow, ...] = Field(max_length=168)
    exceptions: tuple[ExceptionRule, ...] = Field(max_length=366)

    @field_validator('weekly_windows', 'exceptions', mode='before')
    @classmethod
    def immutable_rules(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @field_validator('timezone')
    @classmethod
    def timezone_name(cls, value: str) -> str:
        if value != 'server-local':
            try:
                ZoneInfo(value)
            except (ValueError, ZoneInfoNotFoundError):
                raise ValueError('Use a valid IANA clinic timezone.') from None
        return value

    @model_validator(mode='after')
    def coherent(self) -> Self:
        weekly = defaultdict(list)
        windows: list[Window] = list(self.weekly_windows)
        for window in self.weekly_windows:
            weekly[window.day].append(window)
        for intervals in weekly.values():
            _no_overlap(intervals)
        overrides: dict[str, ClosedDay | SpecialHours] = {}
        time_off = defaultdict(list)
        for rule in self.exceptions:
            if rule.kind == 'time_off':
                time_off[rule.date].append(rule)
            else:
                if rule.date in overrides:
                    raise ValueError('Only one closed-day or hours override is allowed per date.')
                overrides[rule.date] = rule
                if rule.kind == 'hours':
                    _no_overlap(list(rule.windows))
                    windows.extend(rule.windows)
        for day, intervals in time_off.items():
            if day in overrides and overrides[day].kind == 'closed':
                raise ValueError('A closed day cannot also contain time off.')
            _no_overlap(intervals)
        occupied = self.duration_minutes + self.buffer_before_minutes + self.buffer_after_minutes
        if any(minute(w.end) - minute(w.start) < occupied for w in windows):
            raise ValueError('Each bookable window must fit the service and both buffers.')
        return self


class SaveBookingPolicy(Rule):
    base_revision: int = Field(ge=0)
    policy: BookingPolicy
