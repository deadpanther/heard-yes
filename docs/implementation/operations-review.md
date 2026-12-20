# Operational automation review

Claude Opus 5.5 independently reviewed the initial worker and callback identity implementation. It reproduced two blocking bugs, two medium bugs, and an idempotency issue using synthetic SQLite probes. The implementation author applied the fixes below and added regression tests. The fixes have not received a second independent review.

| Finding | Resolution | Regression evidence |
|---|---|---|
| A DST fall-back timestamp stopped the whole worker | Convert each ticket independently and generate a time-review alert for ambiguous legacy times | `test_dst_ticket_produces_review_alert_without_stalling_due_reminders` |
| Uncertain jobs could permanently block approved communications | Pre-claim EHR errors fail without an uncertain effect; verified uncertain jobs have an audited close action; old revisions do not block new approvals | Pre-claim failure, lease recovery, uncertain-send reconciliation, and close-endpoint tests |
| An enrolled `legacy-operator` row could make a shared token appear personal | Reserve the identifier at enrollment and reject it at runtime, including old rows | `test_legacy_shared_actor_is_never_personal_even_if_an_old_enrollment_exists` |
| No-op acknowledgement and resolution wrote false change events | Audit only actual state changes; support audited in-memory fallback transitions when storage recovers | Ownership/resolution and memory-fallback tests |
| Repeating a cancelled schedule appeared successful | Reject closed schedules and avoid duplicate scheduling events | `test_cancelled_schedule_is_not_reported_as_scheduled_again` |
| Production smoke used an older image and missed staff alerts and blocked sends | Rebuild both images after the fixes; enable only sandbox staff alerts and verify that an opted-out send is refused | `scripts/smoke_containers.py` |

The initial reviewer checked backend authorization, fencing, revision binding, appointment binding, opt-outs, and shutdown order. It did not review the UI. Frontend checks cover API scope, acknowledgement, opt-out submission, and closing without resending. Browser interaction, live OIDC, provider delivery, and cross-process concurrency remain unverified. The deployment continues to require one clinic and one backend worker.
