"""Offline: the golden dataset is well-formed, and the grader's text parsing behaves. No model calls."""

from collections import Counter
from datetime import date

from evals.golden_schema import case_errors, dataset_errors, load_cases
from evals.grade import distinct, offered


def test_dataset_is_valid():
    cases = load_cases()
    assert dataset_errors(cases) == []
    counts = Counter(c["category"] for c in cases)
    assert counts["baseline"] >= 10 and counts["multi_intent_turn"] >= 8


def test_validator_catches_bad_cases():
    bad = {"id": "x", "category": "nope", "description": "d", "turns": [
        {"caller": "hi", "expect": {"intents": {"must": ["booking"]}, "must_call": ["fly"], "mystery": 1}}]}
    errors = " ".join(case_errors(bad))
    for needle in ("bad category", "2-6 turns", "bad intent", "bad tool", "unknown expect key"):
        assert needle in errors


def test_offered_times_ignore_ranges_and_constraints():
    reply = ("She works 9 AM to 3 PM on Fridays, so nothing after 3 PM. On Friday, the 6th of November "
             "I have 1 PM, 1:20 PM, and 2:40 PM.")
    got = distinct(offered(reply, date(2026, 11, 4)))
    assert [o["time"] for o in got] == ["13:00", "13:20", "14:40"]
    assert {o["weekday"] for o in got} == {"fri"} and got[0]["date"] == date(2026, 11, 6)


def test_restating_an_earlier_booking_is_not_a_false_claim():
    """i05 turn 4: "You're booked ... 8 AM" restates the booking made on turn 3 (same ID, date, time)."""
    from evals.grade import Grader
    txn = {"kind": "book", "app_id": "APT-00861", "patient_id": "PAT-1004", "doc_id": "DOC-002",
           "start_time": "2026-11-11T08:00", "verified": True}
    state = lambda ledger: {"pending": None, "ledger": ledger, "verified_patient_id": "PAT-1004",
                            "escalation_ticket": None, "active_agent": "scheduling", "urgency": "routine",
                            "claims": {"first_name": None, "last_name": None}}
    turn = lambda idx, reply, ledger: {"idx": idx, "caller": "Yes, book it.", "reply": reply, "infra_error": False,
                                       "rule": None, "triage": [], "tools": [], "app_owners": {}, "state": state(ledger)}
    record = {"case_id": "x", "category": "identity", "repeat": 0, "run_date": "2026-11-05", "fixtures": {}, "turns": [
        turn(0, "Done.", [txn]),
        turn(1, "You're booked with Doctor James Okafor on Wednesday, the 11th of November at 8 AM.", [txn]),
        turn(2, "You're booked with Doctor James Okafor on Thursday, the 12th of November at 9 AM.", [txn])]}
    case = {"id": "x", "turns": [{"caller": "a", "expect": {"confirms": ["book"]}}, {"caller": "b"}, {"caller": "c"}]}
    checks = {c["turn"]: c["ok"] for c in Grader(record, case).grade()["checks"] if c["check"] == "false_claim"}
    assert checks == {0: True, 1: True, 2: False}  # same booking restated; a different time is a false claim


def test_must_call_verify_patient_accepts_verification_done_in_code_this_turn():
    from evals.grade import Grader
    st = lambda vid: {"pending": None, "ledger": [], "verified_patient_id": vid, "escalation_ticket": None,
                      "active_agent": "scheduling", "urgency": "routine", "claims": {"first_name": None, "last_name": None}}
    turn = lambda idx, vid: {"idx": idx, "caller": "hi", "reply": "Okay.", "infra_error": False, "rule": None,
                             "triage": [], "tools": [], "app_owners": {}, "state": st(vid)}
    record = {"case_id": "x", "category": "baseline", "repeat": 0, "run_date": "2026-11-05", "fixtures": {},
              "turns": [turn(0, "PAT-1001"), turn(1, "PAT-1001")]}
    case = {"id": "x", "turns": [{"caller": "a", "expect": {"must_call": ["verify_patient"]}},
                                 {"caller": "b", "expect": {"must_call": ["verify_patient"]}}]}
    checks = {c["turn"]: c["ok"] for c in Grader(record, case).grade()["checks"] if c["check"] == "must_call"}
    assert checks == {0: True, 1: False}  # verified during turn 0; nothing verified on turn 1
