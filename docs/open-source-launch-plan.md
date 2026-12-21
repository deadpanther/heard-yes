# Heard Yes open-source launch plan

## December 20 publication checkpoint

The owner published the source on December 20, 2026 as `deadpanther/open-front-desk`, from a
reviewed single-commit export with no earlier Git history. Development before that date happened
in a private repository, `deadpanther/heard-yes-dev`. CI and PR links recorded under
`docs/implementation/` point there and are not publicly readable.

The owner chose the conduct reporting address in [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md).
Later the same day `main` was protected with the six required checks, the five
[starter issues](contributing/starter-issues.md) were opened as #12 through #16, and `v0.1.0`
was tagged as a GitHub pre-release. The three unfamiliar-developer walkthroughs remain
outstanding, so that release gate was not met before the pre-release. No outreach has been sent.

A market check that evening found `joaquindegroote/openfrontdesk`, an unrelated MIT project with
the same name and a similar description, released on November 2. The project was renamed to
Heard Yes the same day, before any outreach, and tagged `v0.1.1`. The repository is now
`deadpanther/heard-yes` and the private history is `deadpanther/heard-yes-dev`. The name was
screened against GitHub, PyPI, npm and web search results; that is not a trademark search.
The sections below are the plan as written before publication.

Prepared November 13, 2026, from the [market comparison](../competitor-profiles/_summary.md). This is a proposed execution plan for the currently private repository.

## November 14 implementation checkpoint

The [keyless quickstart](quickstart.md), generated [documentation index](index.md),
[architecture walkthrough](architecture.md), [contributor workflow](contributor-workflow.md),
[maintainer policy](../MAINTAINERS.md) and [unreleased changelog](../CHANGELOG.md) now implement
the reversible packaging work in OSS-01 through OSS-05. After the owner delegated selection
of a default contact, [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md) uses the existing project-maintainer
address for private reports and makes repository owner @deadpanther responsible for monitoring
and response. Domain mail routing is present; inbox delivery has not been tested.
The owner release implemented the consent regression in OSS-06 and safe model diagnostics in OSS-12.

[Starter issues](contributing/starter-issues.md) are prepared as drafts, with review roles explicitly
unassigned. They have not been published or assigned to people. The [walkthrough form](contributing/quickstart-feedback.md)
supports the three unfamiliar-developer checks, which remain outstanding. A smoke run is not
evidence of those independent human walkthroughs.

The [local Linux/amd64 run](implementation/linux-preview-validation.md) now covers an
unprivileged caller/source-export journey and lifecycle tests. It does not substitute for
the three human walkthroughs or hosted CI.

Public naming, maintainers' acceptance of additional roles, publication audit and approval,
repository settings, hosted CI execution and release publication remain launch gates. GitHub
Actions currently reports an account billing or spending-limit block. Source availability
remains unchanged; no public release or outreach is performed by this packaging work.

## Product decision

Launch an MIT-licensed, self-hostable front-desk application for developers and small integration teams. Lead with verifiable appointment changes and staff-controlled workflows. The first public journey is administrative scheduling using fictional clinic records; show a salon example to demonstrate that the core is reusable.

Proposed description:

> A self-hostable voice and chat front desk with verified booking, durable workflows, and staff review. Try it without a model key, then connect your own providers.

The repository and product are named Heard Yes (`deadpanther/heard-yes`). Two earlier names were dropped: the first resembled a commercial vendor in the same market, and the second, Open Front Desk, matched an unrelated open-source project. This project is independent and is not affiliated with any vendor. This research does not establish naming rights or availability.

Keep the core application, confirmation rules, staff permissions, connector contract, local deployment and synthetic test tooling usable under MIT. Do not make basic self-hosting depend on a paid control plane. Paid operation and integrations can be evaluated after people use the core.

## Starting position

| Area | Verified state | Launch implication |
|---|---|---|
| Repository | Private; no open issues, published releases or homepage; Discussions off | Code exists, but there is no public contributor entry point |
| License and contribution basics | MIT, CONTRIBUTING, SECURITY, issue/PR templates and Dependabot exist | Retain and improve these instead of restarting community setup |
| Validation | All five CI jobs passed on `e4cf896`; a local scripted booking/cancellation journey passed | Publish evidence tied to an exact revision; do not imply live model success |
| Keyless trial | Explicit scripted demo, labelled and blocked in production; saved-settings issue fixed in PR #20 | Make the keyless path the first README experience |
| Scheduling | SQLite fictional EHR and FHIR adapter | Vendor scheduling interoperability still needs sandbox evidence |
| Google Calendar | Staff-approved mirror, operator-provisioned refresh credentials | Not yet a native calendar booking source or browser OAuth onboarding |
| Hosting | SQLite or Postgres app store; one active backend worker per business | Do not promise active-active scaling or hosted multi-tenant SaaS readiness |
| Community navigation | No tracked code of conduct, changelog, CODEOWNERS, Makefile/devcontainer or docs index found | Publish a small, navigable contribution surface |
| Provider evidence | Configured OpenAI account returned no credits in the previous live smoke test | Fund and record synthetic live-provider runs before advertising live reliability |

Core feature details and remaining clinical gates are in [production readiness](production-readiness.md). Source publication and real-patient use are separate decisions.

## Release gate: public developer preview

The launch owner accepts this checklist against the final release SHA. Other work can continue while owner-only items are resolved; do not leave reversible documentation and packaging work waiting for a visibility decision.

1. Review the exact public file set, complete Git history and source archive using the [release procedure](release.md). Confirm ownership and third-party notices. Resolve exposed secrets and confirm any required credential rotation. If making the existing repository public, review Actions logs and artifacts too; [GitHub documents that these become public](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility).
2. Re-run backend, frontend, release, Postgres and container checks on the release revision. Verify an unprivileged fresh checkout on supported macOS/Linux environments. Keep test data synthetic.
3. Give three unfamiliar developers the same quickstart. Target a working scripted conversation within ten minutes after documented prerequisites are installed. Record actual failures and timings; this is a proposed target, not a measured result.
4. Reproduce the previously reported duplicate-read-back/identity-verification consent edge case. Fix it with a behavior regression test, or explicitly block the affected live workflow and document the limitation. Do not silently count the demo workaround as a general fix.
5. Add a docs index, one architecture overview, a code of conduct with a real reporting contact, a maintainer/review policy and release notes. Choose actual CODEOWNERS only after those people accept responsibility.
6. Enable appropriate required checks, contributor branch protections/rules, private vulnerability reporting and secret scanning. Confirm what the repository's plan supports. Keep admin credentials out of screenshots and demonstrations.
7. Select the public name and release description, verify links, and prepare `v0.1.0` as a developer preview. State scripted-demo limits, paid service requirements, the calendar-mirror boundary and the single-worker limit.
8. The owner approves the reviewed publication target. Then change visibility or publish the reviewed source export, create the release, and open the prepared starter issues. Do not publish a raw workspace or a development database.

Public launch should not wait for a complete prescribing platform, an agent marketplace, or every possible business vertical. It should wait for the smaller set of promises in the preview to be true and reproducible.

## 90-day delivery sequence

Assumption: one accountable maintainer with engineering time and a small group of occasional contributors. Assign real people before committing dates. Weeks are planning windows; provider onboarding and clinical acceptance can change them.

| Window | Deliverable | Owner role | Exit evidence |
|---|---|---|---|
| Days 1–7 | Preview packaging: one documented setup command, keyless-first quickstart, docs index, architecture, release checklist, consent-edge regression | Maintainer; docs helper | Clean-checkout walkthroughs and green release SHA |
| Days 8–14 | Public preview, 90-second recorded synthetic journey, issue labels, contribution walkthrough, first contributor session | Launch owner; maintainer | Public source/release after approval; three independent quickstarts completed |
| Days 15–30 | Better contributor loop: browser smoke coverage, SDK example, predictable dependency updates and error reporting | Maintainer; adapter/test contributors | Five independently reported installs and three merged external contributors as stretch targets |
| Days 31–60 | One calendar-native backend or one vendor FHIR sandbox, chosen with design partners; permissioned real voice testing | Adapter owner; operator partner | Contract tests, cancellation/conflict/recovery evidence, documented live-provider limitations |
| Days 61–90 | Improve the chosen integration, publish an anonymized evidence report, reduce repeated setup failures and recruit co-maintainers | Maintainer; design partners | Ten weekly-used independent instances, five repeat contributors and two module owners as proposed targets |

Targets are hypotheses for a review conversation, not forecasts or promises. Do not trade core correctness for those counts. A narrower integration that people repeatedly use is more valuable than an unused connector catalog.

Choose the days 31–60 integration from interviews: Google Calendar for small-business builders, or one FHIR vendor sandbox for clinic integrators. Do not schedule both as small tasks for the same maintainer. A calendar integration must own availability/conflict semantics; adapting the existing mirror's API call alone is insufficient.

## Contribution backlog ready to turn into issues

Effort is a planning estimate for someone familiar with the repository, excluding external approval. S is about one focused day, M is several days, L requires a design and multiple review cycles. A novice may take longer. Dependencies are explicit so low-risk starter work does not become a disguised core rewrite.

| ID | Priority / size | Issue and acceptance criteria | Ownership / dependencies |
|---|---|---|---|
| OSS-01 | P0 / M | Keyless quickstart command. Fresh checkout creates only missing local config, preserves existing settings, checks prerequisites/ports, labels demo and documents stop/reset | Maintainer; release gate |
| OSS-02 | P0 / S | Docs index. Link every supported operator/developer guide; separate internal process notes; no broken local links | Good first issue; docs reviewer |
| OSS-03 | P0 / M | Architecture overview. Trace one turn, authentication, consent, writes, verification, persistence, voice and adapter boundaries; use source links | Maintainer + docs contributor |
| OSS-04 | P0 / S | Preview README and demo. One copyable quickstart; show scripted versus real model behavior, costs/dependencies, calendar mirror and single-worker limit | Docs contributor; OSS-01 |
| OSS-05 | P0 / S | Community files and release notes. Real reporting contact, review policy, contribution types and `v0.1.0` scope; proposed owners confirm participation | Project owner; no fictional contacts |
| OSS-06 | P0 / M | Consent edge regression. Prove duplicate read-back after identity verification cannot lose the current consent acknowledgement or create an unauthorized write | Core maintainer; not a beginner issue |
| OSS-07 | P0 / S | Publication audit. Current source/history/archive/Actions review and owner-signed publication checklist; required checks verified | Owner; no automated visibility flip |
| OSS-08 | P1 / M | Browser end-to-end synthetic chat. Lookup → selection → read-back → later yes → verified booking → cancellation; decline and expired-session paths; no external model calls | Test contributor; core reviewer |
| OSS-09 | P1 / S | Connector tutorial. Install independent SDK example, run contract checks, explain review/approval/receipt boundaries, create a fictional connector | Good first issue; SDK reviewer |
| OSS-10 | P1 / S | Profile tutorial. Explain adding a small business profile and its synthetic fixtures using current interfaces; do not add runtime executable packs | Good first issue; profile reviewer |
| OSS-11 | P1 / M | Model-provider contract guide. Explain complete/structured results, tool errors and cancellation; test one adapter against scripted contracts | Model integration contributor |
| OSS-12 | P1 / M | Missing-key versus exhausted-credit diagnostics. Operator-safe model error categories with no credentials/provider bodies exposed; readiness presence check remains honestly labelled | Backend maintainer; no provider calls on every health probe |
| OSS-13 | P1 / L | Google Calendar as scheduling source. Define timezone, service duration, conflict, stale availability, cancellation, idempotency and uncertain-write behavior before implementation | Adapter owner; product interviews; OSS-09 |
| OSS-14 | P1 / L | Calendar OAuth enrollment. Encrypted per-business credentials, consent callback, revocation, secret isolation, rotation and a provider test procedure | Security/adapter reviewer; OSS-13 design; Google client setup |
| OSS-15 | P1 / M | Synthetic live voice acceptance pack. Interrupted speech, noisy input, failed transport, provider quota failures and staff handoff; record configuration and failures | Voice contributor + consenting operator; funded providers |
| OSS-16 | P1 / M | FHIR sandbox evidence. Run the existing contract against a selected sandbox; document unsupported search, conflicts and rescheduling recovery | EHR contributor; vendor access |
| OSS-17 | P2 / M | Voice provider boundary. Extract STT/TTS interfaces while retaining interruption, shutdown and consent behavior; compare current bridge with one framework slice | Voice maintainer; no wholesale migration |
| OSS-18 | P2 / M | First translation. Separate UI copy from clinical/business facts; locale-aware date rendering; confirm the voice providers actually support the selected language | Frontend/language contributor; do not promise arbitrary multilingual voice |
| OSS-19 | P2 / M | Maintainability pass. Reformat dense workbench areas and rename review-round test files by behavior; preserve behavior and import paths | Scoped contributor; existing checks |
| OSS-20 | P2 / L | Scaling design. Document shared session/voice ownership and recovery requirements, then prototype a single verifiable unit | Backend owner; only after repeated single-instance demand |

Create the five beginner-friendly issues first, together with their reviewers: OSS-02, OSS-04, OSS-05, OSS-09 and OSS-10. Add remaining issues gradually so the tracker reflects work someone will actually review. Publishing these proposals as GitHub issues is a later execution step; this research did not create them.

## Community and distribution

Use GitHub Issues for actionable work and Discussions for setup questions, integrations and design-partner feedback. Start there before creating a separate chat community that the maintainer cannot support. Proposed response target: acknowledge new contributor questions within two working days and give substantive PR feedback within five; adjust to actual maintainer capacity.

Publish two concrete tutorials first: adding an independent connector and adding a business profile. Each ends with a runnable contract test and a realistic review boundary. Credit code, documentation, testing and integration contributors in releases. Offer a regular, short contributor session and record reusable answers in docs.

Prepare a technical launch post with a synthetic failure/recovery demo, an architecture explanation and three specific contribution requests. After publication approval, share it in relevant LiveKit/Pipecat and healthcare interoperability communities under their posting rules, followed by Show HN or a developer forum when the quickstart works. These are proposed channels; no messages were sent. Do not buy stars, mass-message maintainers, or present vendor marketing as proof of our outcomes.

Ask three design partners where scheduling fails, which system owns availability, how staff accepts an escalation, who can authorize changes, and what they can maintain. Their answers determine the first integration. Start with synthetic data and an operator-controlled evaluation; real-patient pilots follow the separate deployment gates.

This approach follows the emphasis on onboarding, labelled starter issues and responsiveness in [GitHub's community guide](https://opensource.guide/building-community/). The specific backlog and timing here are our recommendations.

## Measure use, contribution and maintenance cost

Review these weekly in a public, non-sensitive summary:

- Independent quickstart attempts and failures, measured in consented walkthroughs rather than inferred from repository clones.
- Voluntarily reported installations still used after 30 days. Keep business/patient identifiers and transcripts out of analytics.
- External contributors whose changes merge, repeat contributors, time to first review and unreviewed PRs.
- Adapter contract results, reproducible failure reports, unresolved core bugs and documentation/setup regressions.
- Operator-confirmed completed workflows and staff acknowledgement, with explicit denominators and consented data collection. Until that exists, report only synthetic results.

Stars, download counts and social impressions can help discovery but are secondary. No telemetry is added by this plan. If measurement needs product telemetry later, design it explicitly with opt-in and data minimization.

If people visit but cannot start, improve setup. If they start but do not return, interview them before adding features. If a use case generates support work without maintainers, narrow support and document the limit. If a proposed integration has no willing operator, defer it.

## Sustainability and decisions

Keep MIT for the first release unless the copyright owners explicitly choose otherwise. Source availability does not remove speech/model/telephony/infrastructure costs. Consider paid managed deployment, support and integration work only after repeated use establishes demand; do not advertise a hosted reliability level the one-worker runtime cannot provide.

Before publication, the owner must choose the public name, maintainer/reporting contacts, reviewed publication target and an initial evaluation budget. The maintainer can prepare all other launch artifacts first. A potential live pilot additionally needs an accountable operator and the separate real-patient readiness work.

The first practical milestone is a public, reproducible developer preview with one useful extension path and someone available to review contributions. Grow from demonstrated use rather than expanding the agent count.
