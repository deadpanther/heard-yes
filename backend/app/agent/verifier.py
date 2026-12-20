"""Transaction verifier: the caller is never told something happened unless it did.

Deliberately deterministic (an LLM judge can hallucinate too):
1. verify_ledger(): re-read the selected EHR for every unverified Transaction the orchestrator
   recorded, and mark it verified only if the row matches exactly.
2. check_reply(): claims in the outgoing reply must be backed by verified transactions:
   - every appointment ID mentioned was created/changed in this session or shown by a tool;
   - every completion claim ("you're booked", "it's cancelled", "I moved it"...), also one before
     a question's last clause, must restate a verified change or an appointment list_appointments
     showed (by ID or spoken date and time, naming no other doctor) that wasn't cancelled or moved
     since; a vague one ("You're all set!") needs a change of its kind verified this turn;
   - a transaction that failed verification is always a problem;
   - every clock time stated came from a tool result or the caller (never invented), and at most
     three distinct times are offered at once.
"""

import logging
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from app.agent.normalize import normalize_for_speech
from app.agent.state import SchedulingState, Transaction
from app.ehr import EhrError, EhrPort, ehr_from_settings

logger = logging.getLogger(__name__)

_APP_ID = re.compile(r"\bAPT-\d{5,}\b")
_CHANGE = r"(?:booked|confirmed|cancell?ed|rescheduled|moved|scheduled|reserved)"
_COMPLETION = re.compile(
    r"\b(?:you['’]?re|you are) (?:all |now )?(?:set|booked|scheduled|confirmed)\b"
    rf"|\b(?:is|are|has been|have been|was|were|now|(?!(?:what|here|there|who|where|how|let)['’])\w+['’]s(?: been)?) (?:all )?(?:{_CHANGE}|set(?! by))\b"
    r"(?! (?:solid|up|full|out)\b)"
    r"|\b(?:i(?:['’]?ve| have)?|we(?:['’]?ve| have))"
    r"(?: (?:just|already|now|also|successfully|gone ahead and|went ahead and))*"
    rf" {_CHANGE}\b"
    rf"|\bwe {_CHANGE} (?:your|it|you|the|that|this|them)\b"
    r"|\b(?:scheduled|booked|got) you (?:in|down|for)\b|\ball done\b"
    r"|^(?:done|booked|cancell?ed|rescheduled|moved|all set)\s*[!.]",
    re.IGNORECASE,
)
# "Sorry, 3 PM is already booked": a slot someone else has, not a change made for the caller. Never
# when the sentence gives it to the caller ("for you", "your", "instead", "now") or names a doctor.
_SLOT_TAKEN = re.compile(r"\b(?:[AP]M|\w+day|tomorrow|slot|time)s? (?:is|are) (?:already )?booked\b", re.IGNORECASE)
_UNAVAILABLE = re.compile(r"\b(?:sorry(?! for| about)|unfortunately|afraid|already)\b", re.IGNORECASE)
_FOR_CALLER = re.compile(r"\b(?:your|for you|you['’]?re|you are|instead|now)\b", re.IGNORECASE)
_CLAUSE_SEP = re.compile(r"\s*(?:,|—|–| - )\s*")
# A question's clause that is negated, part of the question or a condition, or a relative clause
# states nothing: "Nothing is booked yet, shall I...?", "Do you want to keep the visit that's
# scheduled..., or move it?", "Once that's confirmed, would you like...?"
_QUESTION_START = re.compile(
    r"^(?:do|does|did|would|will|shall|should|can|could|is|are|once|if|when|after|before|until|unless)\b", re.I)
_NEGATION = re.compile(r"\b(?:nothing|not|yet)\b|n['’]t\b", re.IGNORECASE)
_RELATIVE = re.compile(r"\b(?:the|your|a|an|any|this)\s+(?:\w+\s+){1,3}?$", re.IGNORECASE)


def _unhedged_claim(clause: str) -> bool:
    """A completion phrase in a question's clause that isn't negated before it, isn't the verb of a
    relative clause ("the visit that's scheduled") and isn't in a question or condition clause."""
    if _QUESTION_START.search(clause):
        return False
    return any(not _NEGATION.search(clause[:m.end()])
               and not (re.match(r"(?:that|which)\b", m.group(), re.I) and _RELATIVE.search(clause[:m.start()]))
               and not re.search(r"\b(?:that|which)\s*$", clause[:m.start()], re.I)
               for m in _COMPLETION.finditer(clause))
_DOCTOR_NAME = re.compile(r"\bDoctor ([A-Z][a-z-]+)")


def _named_providers(text: str, providers: tuple[str, ...] | None) -> list[str]:
    """Provider names a sentence mentions: after the "Doctor" title, or (for a business whose
    providers have no title, given as `providers`) any first or last name in the directory."""
    if providers is None:
        return _DOCTOR_NAME.findall(text)
    return [w for name in providers for w in name.split() if re.search(rf"\b{re.escape(w)}\b", text)]
_BOOK_CLAIM = re.compile(r"\b(?:booked|scheduled|reserved)\b", re.IGNORECASE)
_CANCEL_CLAIM = re.compile(r"cancell?ed", re.IGNORECASE)
# Times as normalize_for_speech writes them: "9 AM", "2:40 PM".
_TIME = re.compile(r"\b(1[0-2]|0?[1-9])(?::([0-5]\d))? ?([ap])\.?m\b", re.IGNORECASE)
_DAY = re.compile(r"\b(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)", re.IGNORECASE)
_RANGE_SEP = re.compile(r"\s*(to|until|till|through|-|–)\s*", re.IGNORECASE)
# Constraint words: the time after them is a bound, not an offer ("nothing after 3 PM", "between 9
# and 11 AM"). Offer-like words ("around", "from", "by", "or later") are checked like any offer.
_RANGE_WORD = re.compile(r"\b(after|before|until|till|between|since|past|through|ends? at|closes at|opens at"
                         r"|between \d{1,2}(?::\d{2})? and|\d{1,2}(?::\d{2})? ?(?:to|-|–))\s*$", re.IGNORECASE)
_OWN = re.compile(r"\b(your|you have|you're booked|you are booked)\b", re.IGNORECASE)
MAX_OFFERED_TIMES = 3
OFFER_PROBLEM = "Offer:"  # prefix of problems about offered times (not about claimed changes)
_MOVE_CLAIM = re.compile(r"\b(moved|rescheduled)\b", re.IGNORECASE)


def _matches(ehr: EhrPort, txn: Transaction) -> bool:
    row = ehr.appointment(txn.app_id)
    if row is None:
        return False
    expected = "booked" if txn.expected_status == "scheduled" else txn.expected_status
    ok = (row.status == expected and row.patient_id == txn.patient_id
          and row.practitioner_id == txn.doc_id and row.start == datetime.fromisoformat(txn.start_time)
          and row.location == txn.location
          and (txn.end_time is None or row.end == datetime.fromisoformat(txn.end_time)))
    if ok and txn.old_app_id:
        old = ehr.appointment(txn.old_app_id)
        ok = old is not None and old.status == "cancelled" and old.patient_id == txn.patient_id
    return ok


def verify_ledger(scheduling: SchedulingState, db_path: str | Path | None = None,
                  *, ehr: EhrPort | None = None) -> list[str]:
    """Check every not-yet-verified transaction against the EHR. Returns problems found."""
    if all(t.verified is not None for t in scheduling.ledger):
        return []
    source = ehr if ehr is not None else ehr_from_settings(db_path=db_path)
    ledger = []
    for txn in scheduling.ledger:
        if txn.verified is not None:
            ledger.append(txn)
            continue
        try:
            matched = _matches(source, txn)
        except EhrError:
            logger.warning("EHR unavailable during transaction verification")
            matched = False
        ledger.append(replace(txn, verified=matched))
    scheduling.ledger = ledger
    failed = [t for t in ledger if t.verified is False]
    for t in failed:
        logger.error("Transaction failed verification: kind=%s turn=%s", t.kind, t.turn)
    return [f"{t.kind} {t.app_id} is not in the database as expected." for t in failed]


def spoken_when(start_time: str) -> str:
    """'2026-11-06T15:00' -> 'Friday, the 6th of November at 3 PM' (as the normalizer says it)."""
    return normalize_for_speech(start_time).rstrip(".")


def reports_exactly(text: str, txn: Transaction) -> bool:
    return txn.app_id in text and spoken_when(txn.start_time) in text


def _hhmm(m: re.Match) -> str:
    return f"{int(m.group(1)) % 12 + (12 if m.group(3).lower() == 'p' else 0):02d}:{int(m.group(2) or 0):02d}"


def stated_times(text: str) -> set[str]:
    """Every clock time in normalized text, as HH:MM."""
    return {_hhmm(m) for m in _TIME.finditer(text)}


def offered_times(reply: str, skip_own: bool = True) -> set[tuple[str, str]]:
    """(day word, HH:MM) of times offered as options. Not offers: range or constraint bounds
    ("9 AM to 5 PM", "after 3 PM") and, with skip_own, times in sentences about the caller's own
    appointments."""
    out, day = set(), ""
    for sentence in re.split(r"(?<=[.?!])\s+", reply):
        found = list(_TIME.finditer(sentence))
        for k, m in enumerate(found):
            day = (_DAY.findall(sentence[:m.start()]) or [day])[-1].lower()
            gap_before = sentence[found[k - 1].end():m.start()] if k else None
            gap_after = sentence[m.end():found[k + 1].start()] if k + 1 < len(found) else None
            between = k and re.match(r"\s*and\s*$", gap_before) and re.search(
                r"between\s*$", sentence[:found[k - 1].start()], re.IGNORECASE)
            bound = (between or (gap_before is not None and _RANGE_SEP.fullmatch(gap_before))
                     or (gap_after is not None and _RANGE_SEP.fullmatch(gap_after))
                     or _RANGE_WORD.search(sentence[max(0, m.start() - 25):m.start()]))
            if not bound and not (skip_own and _OWN.search(sentence)):
                out.add((day, _hhmm(m)))
    return out


def offer_problems(reply: str, scheduling: SchedulingState) -> list[str]:
    problems = []
    # Constraint bounds ("nothing after 12 PM") may paraphrase the caller; only offers must be real.
    unknown = sorted({t for _, t in offered_times(reply, skip_own=False)} - scheduling.known_times)
    if unknown:
        problems.append(f"{OFFER_PROBLEM} states {', '.join(unknown)} (24h), which no tool returned. Only state times "
                        "from tool results.")
    if len(offered_times(reply)) > MAX_OFFERED_TIMES:
        problems.append(f"{OFFER_PROBLEM} offers more than {MAX_OFFERED_TIMES} times. Offer at most "
                        f"{MAX_OFFERED_TIMES}.")
    return problems


def check_reply(reply: str, scheduling: SchedulingState, turn: int,
                providers: tuple[str, ...] | None = None) -> list[str]:
    """Problems with claims in `reply` (normalized text), given what was verified this turn.
    providers: the directory's names when they carry no title (see _named_providers)."""
    this_turn = [t for t in scheduling.ledger if t.turn == turn]
    verified_now = [t for t in this_turn if t.verified]
    problems = [f"Transaction {t.app_id} failed verification." for t in this_turn if t.verified is False]

    allowed_ids = {t.app_id for t in scheduling.ledger if t.verified} | {
        t.old_app_id for t in scheduling.ledger if t.verified and t.old_app_id} | scheduling.known_app_ids
    if scheduling.pending and scheduling.pending.app_id:
        allowed_ids |= {scheduling.pending.app_id}
    problems += [f"Mentions appointment {i}, which no tool returned." for i in set(_APP_ID.findall(reply)) - allowed_ids]

    # A completed change must be reported exactly: its ID and its spoken date and time.
    problems += [f"The reply must state {t.app_id} on {spoken_when(t.start_time)} exactly as completed."
                 for t in verified_now if not reports_exactly(reply, t)]

    claims = [s for s in _statements(reply) if _is_claim(s, providers)]
    if any(not _backed(s, scheduling, verified_now, providers) for s in claims):
        problems.append("Says a booking, change or cancellation happened, but none was completed this turn "
                        "and it doesn't restate an earlier completed one by its ID or date and time.")
    return problems + offer_problems(reply, scheduling)


def _statements(reply: str) -> list[str]:
    """Each sentence; of a question, what comes before its last clause ("You're booked for 3 PM,
    anything else?" still says it's booked) when a clause there makes an unhedged claim."""
    out = []
    for s in re.split(r"(?<=[.?!])\s+", reply):
        if s.rstrip().endswith("?"):
            s = s[:max((m.start() for m in _CLAUSE_SEP.finditer(s)), default=0)]
            if not any(_unhedged_claim(c) for c in _CLAUSE_SEP.split(s)):
                continue
        if s:
            out.append(s)
    return out


def _is_claim(statement: str, providers: tuple[str, ...] | None = None) -> bool:
    if _UNAVAILABLE.search(statement):  # the veto is per clause: "..., but I can offer 4 PM instead" still exempts
        statement = ", ".join(c if _FOR_CALLER.search(c) or _named_providers(c, providers) else _SLOT_TAKEN.sub("", c)
                              for c in _CLAUSE_SEP.split(statement))
    return bool(_COMPLETION.search(statement))


def _claim_kind(sentence: str) -> str | None:
    """None when the claim names no kind ("You're all set", "Done!")."""
    if _CANCEL_CLAIM.search(sentence):
        return "cancel"
    if _MOVE_CLAIM.search(sentence):
        return "reschedule"
    return "book" if _BOOK_CLAIM.search(sentence) else None


def _same_kind(claim: str | None, kind: str) -> bool:
    return claim in (None, kind) or (claim == "book" and kind == "reschedule")


def _backed(sentence: str, scheduling: SchedulingState, verified_now: list[Transaction],
            providers: tuple[str, ...] | None = None) -> bool:
    """A claim restates a verified change, or an appointment list_appointments showed, that is still
    as described: by its ID or spoken date and time, naming no other doctor. Or it is vague (no ID,
    no time: "You're all set with Doctor Okafor!") and a change of its kind, with that doctor, was
    verified this turn."""
    kind, ledger = _claim_kind(sentence), scheduling.ledger
    gone = {t.app_id for t in ledger if t.verified and t.kind == "cancel"} | {
        t.old_app_id for t in ledger if t.verified and t.old_app_id}  # cancelled or moved since
    known = [(t.app_id, t.start_time, t.confirmation) for t in ledger
             if t.verified and _same_kind(kind or "book", t.kind) and (t.kind == "cancel" or t.app_id not in gone)]
    if kind in (None, "book"):
        known += [(i, start, f"Doctor {doctor}") for i, (start, doctor) in scheduling.listed.items() if i not in gone]
    doctors = _named_providers(sentence, providers)
    if any((app_id in sentence or spoken_when(start) in sentence)
           and all(re.search(rf"\b{d}\b", about) for d in doctors) for app_id, start, about in known):
        return True
    if _APP_ID.search(sentence) or _TIME.search(sentence):
        return False
    return any(_same_kind(kind, t.kind) and all(re.search(rf"\b{d}\b", t.confirmation) for d in doctors)
               for t in verified_now)
