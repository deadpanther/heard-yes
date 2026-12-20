"""Business profiles: what changes when the front desk serves another kind of business.

A deployment serves one business, chosen by BUSINESS_PROFILE. Its profile supplies the words the
caller hears, the domain sections of the shared prompts, which roles exist, how callers are
verified, the facts the assistant may state, and the mock directory. Everything else is shared:
voice, triage, two-step consent with code-written read-backs, the reply verifier, escalation,
staff workflows and connectors.

The clinic profile is the original product and renders exactly what it did before profiles
existed (tests/fixtures/clinic_baseline.json). See docs/business-profiles.md to add a profile.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from app.core.config import settings
from app.profile_ids import ProfileId

PROMPT_SECTIONS = frozenset({
    "staff_topics", "facts_topics", "safety", "name_style", "explore_topics", "compare_mentions",
    "insurance_rules", "facts_topics_short", "service_questions", "outside_scheduling", "urgent_examples",
    "routine_note", "provider_details", "other_examples", "needs_human", "scheduling_handles",
    "reason_examples", "identity_fields", "workflow_intents", "role_never", "role_privacy", "role_review",
})


@dataclass(frozen=True)
class BusinessProfile:
    id: str
    name: str                      # spoken in the greeting
    description: str               # "a multi-specialty clinic"
    roles: frozenset[str]          # caller-reachable workflow roles; supervisor and scheduling always exist
    identity_factor: Literal["dob", "phone"]  # checked with the name before any record is shared or changed
    clinical: bool                 # health-care wording in code-written confirmations
    words: tuple[tuple[str, str], ...]  # (regex, replacement) vocabulary for code-written text, in order
    hidden_fields: frozenset[str]  # tool inputs and results this business doesn't use (e.g. insurance)
    prompt: Mapping[str, str]      # domain sections of the shared prompts (app.agent.prompts)
    locations: Mapping[str, dict]  # facts the assistant may state (get_clinic_info)
    policies: Mapping[str, str]
    providers: tuple[dict, ...]    # mock directory for the SQLite store
    customers: tuple[tuple, ...]   # mock customers: (id, first, last, dob, phone, email, plan, member id)
    reasons: Mapping[str, tuple[str, ...]]  # visit reasons by provider specialty, for seeded appointments
    minors_specialty: str | None = None     # the one specialty that only sees customers under 18
    arrive_early_minutes: tuple[int, ...] = ()  # "arrive N minutes early" times the caller may hear
    provider_title: str = "Doctor"  # said before provider names; "" when they go by name alone
    booking_notice: str = ''        # host-written boundary included in booking read-backs and outcomes

    def __post_init__(self):
        if set(self.prompt) != PROMPT_SECTIONS:
            raise ValueError(f"Profile {self.id} prompt sections differ: {set(self.prompt) ^ PROMPT_SECTIONS}")
        for info in self.locations.values():
            preparation = ((info.get('how_to_join'),) if 'how_to_join' in info else
                           (info.get('address'), self.policies.get('arrival'), self.policies.get('what_to_bring')))
            if any(not isinstance(value, str) or not value.strip() for value in preparation):
                raise ValueError(f'Profile {self.id} needs complete visit preparation before it can serve bookings.')

    def reword(self, text: str) -> str:
        """Code-written text in this business's words. Identifiers such as get_clinic_info or
        verify_patient are untouched (no word boundary inside them). Never apply it to caller words."""
        for pattern, replacement in _compiled(self.words):
            text = pattern.sub(replacement, text)
        return text

    @property
    def workflow_kinds(self) -> frozenset[str]:
        from app.agent.registry import AGENTS
        return frozenset(kind for spec in AGENTS if spec.id in self.roles for kind in spec.task_kinds)

    def strip_hidden(self, value):
        """A tool result without the fields this business doesn't use."""
        if isinstance(value, dict):
            return {k: self.strip_hidden(v) for k, v in value.items() if k not in self.hidden_fields}
        if isinstance(value, list):
            return [self.strip_hidden(v) for v in value]
        return value


@lru_cache
def _compiled(words: tuple[tuple[str, str], ...]) -> tuple[tuple[re.Pattern, str], ...]:
    return tuple((re.compile(pattern), replacement) for pattern, replacement in words)


def profiles() -> dict[str, BusinessProfile]:
    from app.profiles import clinic, salon, restaurant, bar, school, university
    result = {module.PROFILE.id: module.PROFILE for module in (clinic, salon, restaurant, bar, school, university)}
    if set(result) != set(ProfileId):
        raise RuntimeError('Installed profiles must match ProfileId.')
    return result


def active() -> BusinessProfile:
    """The configured business. Read at use time, so tests and restarts pick up a change."""
    return profiles()[settings.business_profile]
