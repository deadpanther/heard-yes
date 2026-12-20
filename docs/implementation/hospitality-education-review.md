# Hospitality and education starter review

Claude Opus 5.5 (`claude-opus-5-5`) reviewed candidate `6698aaf` against `990893a`, read-only,
with probes on scratch source copies. It found one booking-path blocker and four smaller issues.
The candidate was kept off main while the root corrected them.

[Full review](t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A03d6c1ba-1719-4636-b17a-7cb9a06126df%3Adelegate-task%3Ahospitality-education-review-20261110).

## Findings and corrections

| Finding | Root correction and regression evidence |
|---|---|
| Booking/reschedule saved successfully but `visit_prep` then raised `KeyError` for missing policies | Supply reviewed arrival/what-to-bring facts for all four domains. Profile construction rejects missing preparation facts before a booking can run. Test the actual model-facing confirmation result, its successful action and preparation text, and absence of tool-failure logs for booking and rescheduling on every domain |
| School staff name Morgan Wells collided with visitor Alex Morgan in the title-free verifier | Rename the fictional staff member Riley Wells; verify that addressing Alex Morgan produces no false second-provider claim |
| Staff footer, empty state and task summary retained clinic/patient labels | Use the business and contact label throughout, including message preferences. Four actual React-rendered login/task-summary/preference cases pass. A stronger production-page check also caught hardcoded workbench/callback browser titles; those now use the same brand |
| Model prompt contained Python tuple syntax for services | Join service names into plain prompt text |
| Notice placement and rewording differed between booking, reschedule and cancel | Prefix every read-back consistently and apply the profile vocabulary to the complete read-back |

The original 1,227-pass verification row accurately recorded those test results, but its "usable
scoped flows" framing overstated what the tests proved. Ledger verification and the caller's
code-added confirmation could pass while the model received an error. Eight strengthened booking
and reschedule cases reproduced that error on all four domains before the fix. The first attempt
at the assertion helper needed correction to distinguish raw scripted assistant blocks from wire
tool results; the corrected cases then failed on `is_error: true`, with the original KeyError.

After these fixes, 59 profile/front-desk checks passed, including clinic/salon compatibility,
booking/reschedule tool results, preparation validation and the name-collision case. Four staff
rendering cases passed. The first full run then exposed an older cancellation-test assumption:
the cancelled appointment's doctor could equal the queued booking's doctor. The same test failed
on a clean archive of base `990893a`. It now checks the two actual read-backs instead of excluding
the doctor's name. A Next lint failure in the new test loader was corrected by renaming its local
module variable. Final checks passed: 1,236 application/eval/SDK tests with three live-HAPI skips,
66 frontend tests, 21 script tests, Ruff and frontend lint. Rebuilt amd64 images passed both
restaurant/school and bar/university smokes, now checking caller and both staff pages.
Final source scans and integration outcomes follow in `decisions.tsv` and the release transcript.
The root applied the fixes; no second delegated review was run.

## Scope and review limits

Clinic caller behavior stays byte-compatible. Salon caller prompts and flows stay compatible;
its staff surface intentionally narrows to seven roles/five request kinds, disables clinical chart
access and blocks legacy disabled kinds. Such rows remain stored; operators must inspect/export
them before upgrading an installation that used those unsupported kinds. This is disclosed in
the profile guide. Internal delivery callbacks and outbound outcome bookkeeping still read their
linked records; they do not grant an execution path for a disabled task.

These are synthetic front-desk starters. Hospitality slots concern host requests; staff confirm
tables, capacity and admission separately. Education slots concern visits and advising, with no
SIS/LMS access, guardian authorization or academic decision authority. Live model/voice/provider,
POS/SIS integration, hosted CI and institutional acceptance remain unverified.

The reviewer checked source/import purity, kind gating, baseline compatibility and notice/verifier
behavior. The reviewer matched the main counts and smoke results to the thread, but did not verify
the 15-contract Postgres count independently or read the complete earlier 102-case run. Ordinary
tests use SQLite; `scripts/check_postgres.py` additionally runs the real Postgres contract module.
