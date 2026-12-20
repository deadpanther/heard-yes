"""Caller identity, the only writer of IdentityState.verified_patient_id.

Two levels:
- identification: look the caller up by the name they give ("who is probably calling");
- verification:   name + the business's identity factor (date of birth, or the phone number on
                  file) must match one record before any record is touched.
"""

import re
from collections import Counter
from datetime import date
from pathlib import Path

from app.agent.state import CallerIdentity, IdentityState
from app.agent.tools.base import ToolError
from app.core.config import settings
from app.ehr import EhrPort, ehr_from_settings
from app.profiles import active as business


_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_ORD = r"(\d{1,2})(?:st|nd|rd|th)?"
_DOB_FORMATS = [  # (pattern, group order) for year/month/day
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\b"), "mdy"),  # US numeric
    (re.compile(rf"\b([a-z]{{3,9}})\.?\s+(?:the\s+)?{_ORD},?\s+(\d{{4}})\b", re.I), "Mdy"),
    (re.compile(rf"\b(?:the\s+)?{_ORD}\s+(?:of\s+)?([a-z]{{3,9}})\.?,?\s+(\d{{4}})\b", re.I), "dMy"),
]


def phone_digits(value: str | None) -> str:
    """The last 10 digits of a phone number ("(415) 555-0142", "+1 415 555 0142"), or "" if it has fewer."""
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else ""


def parse_dob(spoken: str | None, today: date | None = None) -> str | None:
    """A spoken date of birth as YYYY-MM-DD: "March 14th, 1978", "14 March 1978", "3/14/1978",
    "3/14/78", "1978-03-14". None if it isn't a plausible past date. A claim only: verification
    still goes through verify_patient."""
    today = today or date.today()
    for pattern, order in _DOB_FORMATS:
        if not (m := pattern.search(spoken or "")):
            continue
        parts = dict(zip(order, m.groups()))
        month = parts.get("m") or (_MONTHS.index(parts["M"][:3].lower()) + 1
                                   if parts["M"][:3].lower() in _MONTHS else None)
        year = int(parts["y"])
        if year < 100:  # two-digit year: the most recent past one
            year += 2000 if 2000 + year <= today.year else 1900
        try:
            born = date(year, int(month), int(parts["d"])) if month else None
        except ValueError:
            born = None
        if born and date(1900, 1, 1) <= born <= today:
            return born.isoformat()
    return None


def identify_by_name(first_name: str, last_name: str, db_path: str | Path | None = None,
                     *, ehr: EhrPort | None = None) -> CallerIdentity:
    first, last = first_name.strip(), last_name.strip()
    source = ehr if ehr is not None else ehr_from_settings(db_path=db_path)
    rows = source.patients_named(first, last)
    if len(rows) == 1:
        return CallerIdentity("matched", first, last, rows[0].id)
    return CallerIdentity("ambiguous" if rows else "not_found", first, last)


def refresh_identity(identity: IdentityState, db_path: str | Path | None = None,
                     *, ehr: EhrPort | None = None) -> None:
    """Look the caller up once both names are claimed, and again if the name changes."""
    first, last = identity.claims.first_name, identity.claims.last_name
    if not (first and last):
        return
    current = identity.lookup
    if current and (current.first_name.lower(), current.last_name.lower()) == (first.strip().lower(), last.strip().lower()):
        return
    identity.lookup = identify_by_name(first, last, db_path, ehr=ehr)


def verify_patient(
    identity: IdentityState, first_name: str, last_name: str, dob: str | None, db_path: str | Path | None = None,
    turn: int | None = None,
    *, ehr: EhrPort | None = None, phone: str | None = None,
) -> dict:
    """turn: the caller turn of this attempt. Every distinct wrong name+DOB counts against that name,
    even several in one message; only an identical retry within the same turn (a model calling
    twice) is free. A success clears only that name's failures, so a slip for the parent never
    uses up the child's checks, and re-verifying as yourself never reopens the limit for anyone else."""
    if verification_exhausted(identity):
        raise ToolError(business().reword("Too many failed checks. The system hands the caller to clinic staff "
                                          "automatically; don't ask again."))
    source = ehr if ehr is not None else ehr_from_settings(db_path=db_path)
    if business().identity_factor == "phone":
        if not (secret := phone_digits(phone)):
            raise ToolError(f"Bad phone number '{phone}'. Ask for the full 10-digit number on file.")
        matches = [r for r in source.patients_named(first_name, last_name) if phone_digits(r.phone) == secret]
        row, claimed = (matches[0] if len(matches) == 1 else None), {"phone": secret}
    else:
        try:
            secret = date.fromisoformat(dob or "").isoformat()
        except ValueError:
            raise ToolError(f"Bad date of birth '{dob}'. Use YYYY-MM-DD.") from None
        row, claimed = source.find_patient(first_name, last_name, date.fromisoformat(secret)), {"dob": secret}
    if row is None:
        attempt = f"{_target(first_name, last_name)}{secret}|{turn}"
        if attempt not in identity.failed_attempts:
            identity.failed_verifications += 1
            identity.failed_attempts = (*identity.failed_attempts, attempt)
        if identity.verified_patient_id:  # a check for someone else: the verified patient no longer applies
            identity.claim(first_name=first_name, last_name=last_name)
        # Same wording whether the name or the date of birth was wrong: never reveal which
        # names exist in our records.
        raise ToolError(business().reword(
            "No record matches that name and date of birth. Tell the caller you couldn't find a "
            "record matching those details, without saying whether the name exists"
            + (". The system now hands them to clinic staff automatically; don't ask again."
               if verification_exhausted(identity) else
               ", and ask them to spell their last name and repeat their date of birth.")))
    identity.claim(first_name=row.first_name, last_name=row.last_name, **claimed)
    identity.verified_patient_id = row.id
    target = _target(row.first_name, row.last_name)
    identity.failed_attempts = tuple(a for a in identity.failed_attempts if not a.startswith(target))
    return {"verified": True, "name": f"{row.first_name} {row.last_name}"}


def _target(first_name: str, last_name: str) -> str:
    """Whose record a check was for: the start of each failed_attempts entry ("first|last|dob|turn")."""
    return f"{first_name.strip().lower()}|{last_name.strip().lower()}|"


def verification_exhausted(identity: IdentityState) -> bool:
    """Too many wrong name+DOB checks not cleared by a success: max_verification_attempts for one
    name, or twice that across names (guessing over many names stays bounded). Staff must take
    over (possibly a new patient)."""
    limit = settings.max_verification_attempts
    per_name = Counter(a.rsplit("|", 2)[0] for a in identity.failed_attempts)
    return (len(identity.failed_attempts) >= 2 * limit or max(per_name.values(), default=0) >= limit
            or identity.failed_verifications >= 2 * limit)


def is_doctor_name(first_name: str, last_name: str, db_path: str | Path | None = None,
                   *, ehr: EhrPort | None = None) -> bool:
    """A full name that is one of our doctors' (the small triage model may report it as the patient)."""
    source = ehr if ehr is not None else ehr_from_settings(db_path=db_path)
    name = f"{first_name.strip()} {last_name.strip()}".casefold()
    return any(d.name.casefold() == name for d in source.practitioners())


def identity_note(identity: IdentityState) -> str | None:
    """System-note line describing identity status. Code-derived (the verified name is the
    record's); contains no caller text."""
    if verification_exhausted(identity):  # checked first: verify_patient refuses from now on
        return ("Patient not verified, and no more name and date of birth checks are allowed: clinic staff "
                "will verify this caller. Don't ask for name or date of birth again, and don't share or "
                "change any record.")
    if identity.verified_patient_id:
        name = f"{identity.claims.first_name} {identity.claims.last_name}"
        return (f"Patient verified: {name} (name and date of birth matched a record). Don't ask for name "
                "or date of birth again; changes and appointment lookups are for this patient.")
    claims = identity.claims
    named = claims.first_name and claims.last_name
    # Failures for the patient now named (any, without a full name): a slip for someone else (the
    # parent, re-verified since) doesn't apply to a newly named child.
    target = _target(claims.first_name, claims.last_name) if named else ""
    if any(a.startswith(target) for a in identity.failed_attempts):
        return ("Patient not verified: a name and date of birth check found no matching record. Tell the "
                "caller you couldn't find a record matching those details and ask them to spell their last "
                "name and repeat the date of birth.")
    # Never depends on whether the name is on file: the model must not be able to reveal it.
    if named:
        return ("Patient not verified. Verify name and date of birth before sharing or changing any record. "
                "Don't tell the caller whether a name is on file.")
    return None
