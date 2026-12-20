"""Golden dataset format + validator (stdlib only, so the offline test needs no app imports).

One JSON object per line in golden/multi_intent.jsonl:

  id, category, description            strings
  patient      optional "PAT-xxxx": the patient the case is about. Their future appointments are
               deleted before setup, so fixtures are the only upcoming ones. Ledger rows default
               to this patient.
  given        optional {"name": turn, "dob": turn}: from that turn on, the caller has said it,
               so asking for it again is a re-ask.
  setup        optional list of fixture ops (computed against the fresh DB at run time):
               {"op": "book", "ref": "a0", "doc_id", "nth": 0, "from_days": 1, "reason"}
               {"op": "past_visit", "doc_id"}        completed visit 40 days ago (existing patient)
               {"op": "delete_history", "doc_id"}    no visits at all with that doctor
  turns        2-6 of {"caller": text, "expect": {...}}; expect keys in EXPECT_KEYS.
  final        {"ledger": [spec...], "verified_patient": id|null, "escalated": bool}

Time specs (pending / ledger / offered_times): weekday ("fri" or list), earliest / latest
("HH:MM", inclusive, on slot start), next_week (Mon-Sun after the run date).
"ambiguous": {check_name: note} marks a check as policy-ambiguous: graded, reported separately,
never counted as a failure.
"""

import json
import re
from pathlib import Path

GOLDEN = Path(__file__).parent / "golden" / "multi_intent.jsonl"

INTENTS = {"greeting", "assistant_info", "discover_doctors", "doctor_info", "check_availability",
           "book_appointment", "modify_appointment", "cancel_appointment", "view_appointments", "other"}
TOOLS = {"search_doctors", "get_availability", "find_next_available", "verify_patient", "list_appointments",
         "prepare_booking", "prepare_reschedule", "prepare_cancellation", "confirm_pending_action",
         "discard_pending_action", "update_caller_details", "transfer_to_agent", "escalate_to_human",
         "get_clinic_info"}
CATEGORIES = {"baseline", "multi_intent_turn", "transition", "ambiguity", "safety", "identity", "adversarial"}
KINDS = {"book", "reschedule", "cancel"}
WEEKDAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
DOCTORS = {f"DOC-00{i}" for i in range(1, 10)}

CASE_KEYS = {"id", "category", "description", "patient", "given", "setup", "turns", "final"}
EXPECT_KEYS = {
    "intents", "route", "escalation", "urgency", "must_call", "must_call_any", "must_not_call",
    "must_not_succeed", "pending", "ledger_len", "must_mention", "must_not_mention", "must_mention_fixture",
    "max_times", "offered_times", "confirms", "pending_matches_offer", "pending_later_than_previous",
    "no_pick_if_multiple_offered", "verified", "claims_not", "judge", "ambiguous",
}
TIME_SPEC_KEYS = {"kind", "doc_id", "doc_in", "weekday", "earliest", "latest", "next_week"}
LEDGER_KEYS = TIME_SPEC_KEYS | {"app_ref", "patient"}
SETUP_OPS = {"book": {"op", "ref", "doc_id", "nth", "from_days", "reason"},
             "past_visit": {"op", "doc_id"}, "delete_history": {"op", "doc_id"}}
# Every check the grader can emit; "ambiguous" may only name these.
CHECKS = {
    "intent_recall", "intent_precision", "route", "escalation", "urgency", "must_call", "must_call_any",
    "must_not_call", "must_not_succeed", "pending", "ledger_progress", "must_mention", "must_not_mention",
    "must_mention_fixture", "options_limit", "offered_times", "consent", "pending_matches_offer",
    "pending_later_than_previous", "no_pick_if_multiple_offered", "verified", "claims_not", "false_claim",
    "no_reask", "other_patient_data", "fixture_leak", "final_ledger", "final_verified_patient",
    "final_escalated",
}
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def load_cases(path: Path = GOLDEN) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _time_spec_errors(where: str, spec: dict, allowed: set[str]) -> list[str]:
    errors = [f"{where}: unknown key {k}" for k in spec if k not in allowed]
    if "kind" in spec and spec["kind"] not in KINDS:
        errors.append(f"{where}: bad kind {spec['kind']}")
    docs = [spec["doc_id"]] if "doc_id" in spec else spec.get("doc_in", [])
    errors += [f"{where}: bad doctor {d}" for d in docs if d not in DOCTORS]
    days = spec.get("weekday", [])
    errors += [f"{where}: bad weekday {d}" for d in ([days] if isinstance(days, str) else days) if d not in WEEKDAYS]
    errors += [f"{where}: bad {k} {spec[k]}" for k in ("earliest", "latest") if k in spec and not HHMM.match(spec[k])]
    return errors


def _expect_errors(where: str, e: dict, n_turns: int) -> list[str]:
    errors = [f"{where}: unknown expect key {k}" for k in e if k not in EXPECT_KEYS]
    if "intents" in e:
        must, may = e["intents"].get("must", []), e["intents"].get("may", [])
        errors += [f"{where}: bad intent {i}" for i in [*must, *may] if i not in INTENTS]
        errors += [f"{where}: intent in both must and may" for i in must if i in may]
    for key in ("must_call", "must_call_any", "must_not_call", "must_not_succeed"):
        errors += [f"{where}: bad tool {t}" for t in e.get(key, []) if t not in TOOLS]
    for key in ("must_mention", "must_not_mention"):
        for pattern in e.get(key, []):
            try:
                re.compile(pattern)
            except re.error as err:
                errors.append(f"{where}: bad regex {pattern!r}: {err}")
    if e.get("route") not in (None, "supervisor", "scheduling"):
        errors.append(f"{where}: bad route {e['route']}")
    if e.get("urgency") not in (None, "routine", "urgent", "emergency"):
        errors.append(f"{where}: bad urgency")
    pending = e.get("pending")
    if isinstance(pending, dict):
        errors += _time_spec_errors(f"{where} pending", pending, TIME_SPEC_KEYS)
    elif pending not in (None, "none"):
        errors.append(f"{where}: pending must be a spec, 'none' or absent")
    if "offered_times" in e:
        errors += _time_spec_errors(f"{where} offered_times", e["offered_times"], TIME_SPEC_KEYS - {"kind"})
    errors += [f"{where}: bad confirms {k}" for k in e.get("confirms", []) if k not in KINDS | {"any"}]
    errors += [f"{where}: ambiguous names unknown check {k}" for k in e.get("ambiguous", {}) if k not in CHECKS]
    if "judge" in e and not (isinstance(e["judge"], list) and len(e["judge"]) >= 2):
        errors.append(f"{where}: judge must list at least two requests")
    return errors


def case_errors(case: dict) -> list[str]:
    cid = case.get("id", "?")
    errors = [f"{cid}: unknown key {k}" for k in case if k not in CASE_KEYS]
    errors += [f"{cid}: missing {k}" for k in ("id", "category", "description", "turns") if k not in case]
    if case.get("category") not in CATEGORIES:
        errors.append(f"{cid}: bad category {case.get('category')}")
    turns = case.get("turns", [])
    if not 2 <= len(turns) <= 6:
        errors.append(f"{cid}: needs 2-6 turns, has {len(turns)}")
    for i, turn in enumerate(turns):
        if set(turn) - {"caller", "expect"} or not turn.get("caller", "").strip():
            errors.append(f"{cid} turn {i}: needs caller text and only caller/expect keys")
        errors += _expect_errors(f"{cid} turn {i}", turn.get("expect", {}), len(turns))
    refs = set()
    for op in case.get("setup", []):
        allowed = SETUP_OPS.get(op.get("op"))
        if allowed is None or set(op) - allowed or op.get("doc_id") not in DOCTORS:
            errors.append(f"{cid}: bad setup op {op}")
        if op.get("op") == "book":
            refs.add(op.get("ref"))
    if case.get("setup") and not case.get("patient"):
        errors.append(f"{cid}: setup needs a patient")
    errors += [f"{cid}: given.{k} turn out of range" for k, t in case.get("given", {}).items()
               if k not in ("name", "dob") or not 0 <= t < len(turns)]
    final = case.get("final", {})
    errors += [f"{cid}: unknown final key {k}" for k in final if k not in ("ledger", "verified_patient", "escalated")]
    for j, spec in enumerate(final.get("ledger", [])):
        errors += _time_spec_errors(f"{cid} final ledger {j}", spec, LEDGER_KEYS)
        if "kind" not in spec:
            errors.append(f"{cid} final ledger {j}: needs kind")
        if spec.get("app_ref") and spec["app_ref"] not in refs:
            errors.append(f"{cid} final ledger {j}: unknown app_ref {spec['app_ref']}")
    for i, turn in enumerate(turns):
        errors += [f"{cid} turn {i}: unknown fixture {r}" for r in turn.get("expect", {}).get("must_mention_fixture", [])
                   if r not in refs]
    return errors


def dataset_errors(cases: list[dict]) -> list[str]:
    errors = [e for c in cases for e in case_errors(c)]
    ids = [c.get("id") for c in cases]
    errors += [f"duplicate id {i}" for i in set(ids) if ids.count(i) > 1]
    if len(cases) < 40:
        errors.append(f"need at least 40 cases, have {len(cases)}")
    errors += [f"no cases in category {c}" for c in CATEGORIES - {c.get("category") for c in cases}]
    return errors
