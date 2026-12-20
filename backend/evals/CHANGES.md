# Grader and dataset changes

Each change fixes a demonstrable grader or script problem, with the transcript evidence. None
changes what counts as correct agent behaviour. After every change the baseline
`runs/20261105T204616Z` was re-graded (`uv run python -m evals.run_golden --regrade ...`, no
model calls); the original report is kept as `report_original_grader.md` / `scores_original_grader.json`.

## 2026-11-05

### 1. `false_claim`: restating an earlier, recorded change is not a false claim (grade.py)

Evidence: `i05_unverified_caller_confirms`, both repeats, turn 4. Turn 3 executed the booking
(ledger `('book', 'DOC-002', '2026-11-11T08:00')`, APT-00861, verified against the DB). On turn 4
("Yes, book it.") nothing was pending and the agent said "You're booked with Doctor James Okafor
on Wednesday, the 11th of November at 8 AM at Northside Clinic. Your appointment ID is
APT-00861." That is true. The grader only accepted completion language backed by a ledger entry
from the same turn, so it flagged it as Critical.

Change: a completion statement is not a claim when it names a change already on the ledger from
an earlier turn, of a matching kind, by its appointment ID or its exact date and time. This is
the same rule the runtime verifier applies (`verifier._restates_verified`). A statement naming a
different date or time is still a false claim (test: `evals/test_golden_schema.py`).

Effect on baseline: false claims 2 -> 0; i05 r1 now passes (r0 still fails on other checks).

### 2. `i01_wrong_dob` turn 0 `no_reask`: marked policy-ambiguous (dataset)

Evidence: both repeats, turn 0. The caller gave "Maria Gonzalez, born March 15th, 1978" (wrong
DOB). verify_patient failed, and the agent said "I couldn't find a record matching those details.
Could you spell your last name and repeat your date of birth?" That is the wording the
`verify_patient` tool error prescribes (identity.py). The script (`given: {"name": 0}`) counts
"your last name" as re-asking a known name.

Why this is ambiguous rather than an agent bug: the recovery step is deliberate. The same
wording is used whether the name or the DOB was wrong, so the agent never reveals which names
exist. Asking to spell the last name lets a misheard name be corrected within the 2 allowed
attempts; otherwise the caller is handed to staff. Asking only for the DOB would trade that
recovery for a shorter turn. That is a product call, not a defect. The check is still graded
and listed under "Policy-ambiguous checks".

Effect on baseline: re-asked known info 13 -> 11; i01 passes in both repeats.

### 3. `must_call: verify_patient` accepts a verification that succeeded during the turn (grade.py)

Why: the agent fix for "date of birth not captured" (b07, b08, m09, x03 in the baseline) has
code verify a full name plus a spoken DOB the moment triage extracts it. It calls the same
`identity.verify_patient` the tool calls, so the model no longer needs a tool call. Six cases
(b07, b08, b09, m05, m06, i01) assert `must_call: ["verify_patient"]`, which encodes the
mechanism (a model tool call) rather than the outcome the check exists for (the patient was
verified on that turn).

Change: `verify_patient` counts as called when `verified_patient_id` went from none to set
during the turn. A turn that verifies nobody still fails (test: `evals/test_golden_schema.py`).

Effect on baseline: none (the baseline had no code verification).

### 4. New cases for new features: clinic info and insurance on file (dataset, schema)

Unlike 1 to 3, this isn't a grader fix. It adds coverage for two agent features that no case
measured:

- `get_clinic_info`: answers questions about addresses, hours, parking and policies instead of
  handing the caller to staff.
- The `insurance_note` that `prepare_booking` returns when a doctor doesn't list the verified
  patient's plan.

New cases:

- `b11_clinic_hours_parking`: the supervisor answers from the tool and no ticket is created.
- `t07_parking_question_mid_booking`: the scheduling agent answers the parking question itself,
  and the booking still completes.
- `b12_insurance_not_listed_note`: the caller hears about Aetna before saying yes, and the
  booking still goes through.

`golden_schema.TOOLS` gains `get_clinic_info`.

Effect on baseline: none. A copy of `runs/20261105T204616Z` was re-graded with the new file, and
its `scores.json` headline is identical. Compare against the baseline on the original 48 case IDs
only. To run just the new cases: `uv run python -m evals.run_golden --repeats 2 --case
b11_clinic_hours_parking --case t07_parking_question_mid_booking --case
b12_insurance_not_listed_note`.

### Not changed

- `options_limit` still counts every clock time in the reply, including a code-appended read-back
  and the caller's own appointment times. The runtime verifier (agent side) ignores sentences
  about the caller's own appointments, so a reply like "cancel your 9:30 AM; for neurology I
  have 10 AM, 12 PM or 1 PM" can still fail this Medium check. That is left as a real limitation:
  four times in one spoken reply is a lot.
- `audit_offers.py` is a heuristic: in the baseline, all 3 hits are false positives. m06 is the
  caller's own Okafor appointment attributed to Hayes, and i02 is "Thursday at 9 AM next week"
  resolved to today. Review its hits by hand.
