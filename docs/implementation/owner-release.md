# Owner release execution

Started November 13, 2026. User instruction: implement the recommended owner/staff features.

## Definition of done

The first owner release implements roadmap O02/O03/O04/O09/O10/O21/O24/O26/O29 as usable authenticated workflows. Completion requires behavior tests, frontend lint/build, real synthetic UI exercise and an accurate roadmap. A feature that only displays a control or stores unused configuration is not complete.

The foundation is the previously verified callback triage, with 92 frontend tests and 28 focused backend tests, plus the researched launch plan. These are committed before starting isolated implementation work.

## Units and ownership

1. Callback operations: server-side private search, full-history pagination, accurate totals and deliberate versioned ownership handover. Own escalation storage/routes/schemas and the callback UI/client. Preserve the priority fix and existing operational access checks.
2. Team administration: personal-admin member listing, enrollment, revocation and token rotation, with one-time token display and last-admin protections. Own the team service/router, narrow auth-store changes, a standalone UI panel/client and behavior tests.
3. Booking administration: actual editable local scheduling duration/buffers/hours/date exceptions, applied to availability and rechecked at booking. Own local booking-policy storage/router, SQLite EHR integration and a standalone UI panel/client. Existing FHIR sources remain authoritative and cannot silently accept ignored local settings.
4. Owner integration: authenticated needs-attention overview, failure/recovery entry points, safe connection diagnostics and synthetic scenario/configuration preview. Own the overview/settings integration, navigation/proxy wiring and common release checks.

Implementation workers use isolated checkouts from the committed baseline. They must not alter another unit's files, run live providers, change real staff accounts or create public releases. Integration is sequential with each unit verified before the next is accepted.

## Release boundaries

- Models cannot grant staff authority, approve their own actions or claim an unverified external write.
- Search terms stay out of URLs and request logs. Staff tokens stay in page memory; issued credentials are returned only at enrollment/rotation.
- Handover is not acceptance by the next staff member. Preserve that distinction and reject stale updates.
- One business per runtime and one active worker remain supported. No shared multi-tenant runtime is introduced.
- Booking settings must affect the actual local source. FHIR remains the vendor's source; do not rewrite its schedule from a local settings form.
- Native calendar sourcing, browser OAuth, other messaging channels and payments are later integration units. Do not report them as delivered by this first release.
- Live provider success and clinical acceptance require their own evidence. The local server remains in labelled scripted demo mode while the configured model account lacks credit.

## Verification

Capture regression behavior first, then implement. Verify unauthorized, wrong-business, revoked-identity and stale-revision refusals where new writes are introduced. Verify state changes through actual services and source reads. UI tests use disposable synthetic data and existing-role boundaries.

Run the full offline suites, frontend build/lint, release file checks and secret scan after integration. Restore normal local servers at the end. Keep the decision log in `owner-release-decisions.tsv` alongside this plan.

## Source-informed delivery clarification

The local source has one service/duration per existing provider. O09 therefore delivers real duration/buffer/window controls for that source, not an independent multi-service catalog or provider/location enrollment. Those extensions remain explicitly partial in the roadmap. No external-calendar scheduling claim is made.

The owner acceptance command is `uv run --locked --project backend python scripts/rehearse_pilot.py --suite owner`. It exercises actual HTTP/service/source behavior on isolated synthetic data, including seven enrollment, handover, credential, booking, configuration and recovery gates. Browser integration and independent review are separate final checks.

The completed checks, independent review dispositions and source references are recorded in
[owner release validation](owner-release-validation.md).
