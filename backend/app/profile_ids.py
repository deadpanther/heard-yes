"""Installed profile identifiers; stdlib-only for offline tools and deployment generation."""
from enum import StrEnum


class ProfileId(StrEnum):
    CLINIC = 'clinic'
    SALON = 'salon'
    RESTAURANT = 'restaurant'
    BAR = 'bar'
    SCHOOL = 'school'
    UNIVERSITY = 'university'
