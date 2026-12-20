# Open Front Desk rename

The project is named Open Front Desk. The default fictional clinic is Meridian Health.
The other five business profiles retain their names.

The rename covers the caller and staff interfaces, page metadata, spoken greetings,
API title defaults, synthetic contact emails, clinic fixture, documentation, deployment
smoke expectations, and source archive names. The ecosystem research no longer includes
the former brand's commercial product. The archive is
`dist/open-front-desk-source.tar.gz`, with files under `open-front-desk/`.

## Verification

- 168 backend tests pass across business profiles, inbound and outbound calls, startup
  checks, FHIR adapters, and the offline pack compiler.
- All 76 frontend tests pass. ESLint, TypeScript, and the Next.js production build pass.
- Built caller, callback, and workbench pages contain the new clinic name and no former branding.
- All 21 script tests pass. Ruff passes with `backend/pyproject.toml`; actionlint and release checks pass.
- After the review fixes, 42 SDK and startup tests pass, and the standalone SDK and example
  plugin build and install successfully in an isolated environment.
- The isolated, scripted pilot rehearsal passes all 11 gates. It does not call a live model.
- The clinic fixture is identical to the previous fixture after substituting only the
  clinic name. The synthetic email default changes separately in the seed code.
- Publishable working-tree files and the exported archive have no case-insensitive
  matches for the former brand. Gitleaks finds no secrets in the extracted archive.

Run the backend coverage from `backend/`:

```bash
uv run --locked pytest -q tests/test_business_profiles.py tests/test_salon_profile.py tests/test_service_profiles.py tests/test_phone_calls.py tests/test_outbound_calls.py tests/test_startup_checks.py tests/test_fhir_adapter.py tests/test_business_pack_compiler.py
```

Run frontend checks from `frontend/`:

```bash
npm test
npm run lint
npm run build
```

From the repository root, run the release tooling:

```bash
python3 -m unittest discover -s scripts/tests
actionlint .github/workflows/ci.yml
python3 scripts/check_release.py
python3 scripts/export_source.py
```

## Upgrade and scope

Existing FHIR deployments must preserve their configured appointment identifier URI.
The new default applies to demo installations. See
[Identifier namespace on upgrades](../ehr-integration.md#identifier-namespace-on-upgrades).

The workspace folder and Git remote repository slug are unchanged. Existing Git history,
runtime records, and ignored QA evidence are preserved. Renaming the source does not rewrite
stored transcripts or audit records. Restart or rebuild deployed services to load the new branding.

The stale source archive and checksum have been removed. The experimental live-QA launcher
is preserved locally at `dist/browser-qa/browser_qa.py`, outside the public source bundle.
SDK descriptive text uses Open Front Desk; its installed package and import names remain stable.

Real AI conversation tests remain blocked by exhausted credits on the unchanged OpenAI
model. Live email remains blocked because no sending account is configured. The rename's
automated checks do not establish that every live integration works.

## Independent review

Claude Opus 5.5 found no blocking rename defects in the
[independent review](t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A3e76fbc1-522e-4ba1-9a84-130c959c0473%3Adelegate-task%3A7a25d3b2-9c83-47fc-937f-0aebb2c1eb4c).
Root addressed the packaging, SDK prose, FHIR recovery instructions, and lint-report wording findings.

The reviewer noted that "anything else" could mean a different name from the offered options.
Root interpreted it as permission to choose a replacement and kept the announced Open Front Desk
name. No repository rename or public publication has been performed.

The initial Ruff invocation from the repository root applied Ruff defaults to scripts without a
project config. It reported script style findings, including the new experimental launcher.
The explicit `backend/pyproject.toml` configuration passes and matches the backend CI rule set.
The earlier decision-log wording calling those findings unrelated and pre-existing is superseded.
