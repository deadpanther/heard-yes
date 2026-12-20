"""Clinic wall-clock time. Doctor hours and appointment times are stored as naive clinic-local
times, so every scheduling "now" must be too: CLINIC_TIMEZONE (an IANA name) when set, else the
server's local time (startup warns; a container's local time is usually UTC)."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.config import Settings, settings


def clinic_now(config: Settings = settings) -> datetime:
    tz = config.clinic_timezone
    return datetime.now(ZoneInfo(tz)).replace(tzinfo=None) if tz else datetime.now()
