# Security policy

## Report privately

Use the repository's GitHub **Security → Report a vulnerability** feature when available. If it is disabled, ask a maintainer to enable private reporting without posting vulnerability details. Do not include credentials, patient information, session tokens, or working exploit instructions in public issues.

Describe the affected revision, reproduction with synthetic data, impact, and a proposed fix if you have one. The project has no guaranteed response time or commercial support agreement.

## Supported code

Security fixes target the latest default branch. Operators must track dependency and release updates. Older deployments are not maintained as separate release lines.

## Boundaries

- Chat session IDs are bearer credentials. Possession grants access to that conversation. Name and date of birth verification limits record access but does not prove a person's identity.
- The production gateway protects chat and voice setup with HTTPS and a password. Staff APIs accept individual tokens or locally enrolled OIDC identities, enforce clinic and role scope, and record review and callback-queue actions. The legacy shared token is an operator identity, not a named person. Strong patient authentication is still deployment work.
- The backend and frontend have no published ports in the production compose configuration. Do not expose them directly or enable `TRUST_PROXY_HEADERS` outside an isolated trusted proxy setup.
- Model, speech, and EHR providers can receive sensitive text or audio. Configure applicable data handling, contracts, retention, access, and regional requirements before patient use.
- Triage and reply verification are fallible checks. The assistant is not a replacement for emergency services or clinical judgment.
- Staff tickets are recorded locally. Automatic generic staff alerts require an explicit destination policy and are off by default. Patient reminders require approval of the exact message, an active individual staff identity, a current appointment, and consent. Channel opt-outs block sends before the execution claim. An opt-out or cancellation cannot recall an action already in flight.
- Optional signed inbound SMS STOP events add a recipient-level suppression without granting patient access. START alone cannot lift it. Resumption requires an active individual staff member, verification evidence, the latest STOP event, and the exact workflow revision. Provider configuration and live delivery remain deployment responsibilities.
- FHIR interoperability has offline tests and a synthetic local HAPI check. Confirm vendor capabilities, booking conflict guarantees, authorization, and recovery in the actual vendor sandbox. Medication reconciliation records staff review; it does not prescribe or transmit a pharmacy order.

## Credentials and data

Use a secret manager or protected runtime environment files. Never put keys in images, browser variables, commits, logs, or public artifacts. Rotate any credential that has appeared in a transcript or log before production use. Keep backups encrypted and access-controlled. Preserve the FHIR app database and appointment counter.

`python3 scripts/check_release.py` rejects private file types and generated records in release contents. Gitleaks scans history and the exported source in CI. These checks reduce accidental disclosure; maintainers must still review additions for private information and third-party rights.
