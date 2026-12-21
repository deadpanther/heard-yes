# AI front-desk market and open-source comparison

Researched November 13, 2026. Repository baseline: `e4cf896`.

## Recommendation

Open-source this as a developer-focused front-desk application with inspectable booking authorization, verified writes, recovery, and staff review. Start with one complete administrative workflow. Keep the existing MIT license.

The category is already occupied. Self-hosting, voice, appointment booking, multi-business presets, and keyless previews are useful but insufficient differentiation. Several repositories already advertise those capabilities. Our proposed advantage is the combination of application-level controls and reproducible failure-case evidence, packaged so other developers can actually extend it. That is a positioning hypothesis, not a verified claim of uniqueness.

The immediate product gap is calendar-native booking. Our Google connector is an approved event mirror; the EHR remains the booking source. Browser OAuth enrollment and Google Calendar as a scheduling source are explicitly unfinished in [our Google onboarding guide](../docs/google-calendar-onboarding.md).

## Research scope and limits

- Reviewed official product pages for eight commercial offerings.
- Queried GitHub repository search for receptionist/voice, healthcare/voice-agent, self-hosted AI receptionist, and open-source front-desk projects. Search is a discovery sample, not an exhaustive census.
- Collected metadata, README, license endpoint, default-branch commit, latest release and root-directory evidence for 22 selected repositories. See the [dated inventory](raw/github/2026-11-13/inventory.json).
- Checked the current local application guides and GitHub repository settings. The repository is private, has no open issues or published releases, and has Discussions disabled. CI on the current `main` revision passed.
- Competitor capabilities below are documented claims, not results of installing or load-testing their products. A missing feature in a reviewed page is unknown, not proof of absence. Stars and recent commits are discovery/maintenance signals, not evidence of correctness, adoption, or clinical suitability.
- Reviewed pricing is a dated snapshot. Plan units differ; no normalized cost or ROI comparison was measured. No SEO, traffic, customer-count or market-share estimates were purchased or inferred.
- Full local source captures are ignored under `raw/*/*/scrapes/`. Publicly shareable findings, provenance and repository metadata are separate from those captures.

## Commercial offerings

These are marketed as hosted products. The reviewed pages did not provide a license to self-host the complete commercial service. Public SDKs and examples would not establish that right.

| Offering | Documented overlap | Commercial basis observed | What to learn |
|---|---|---|---|
| [Assort Health](https://www.assorthealth.com/inbound) | Specialty scheduling, appointment changes, refill/records requests, deterministic scheduling decisions | Demo-led; no tariff on reviewed inbound page | Specialty rules and exception handling are established competition, not an unused idea |
| [Hyro](https://www.hyro.ai/solutions/scheduling/) | Multi-channel scheduling, provider rules, EHR availability | Demo-led; no tariff on reviewed scheduling page | Integration depth and operator visibility matter |
| [Arini](https://www.arini.ai/) | Dental receptionist, patient communications, scheduling | Demo-led; no numeric tariff established from reviewed homepage | A narrow vertical can support a clear product story |
| [My AI Front Desk](https://www.myaifrontdesk.com/pricing) | Small-business receptionist plus communication/CRM tools | $99 monthly, or $79/month billed annually; 200 voice minutes included | Onboarding competes with an inexpensive packaged service |
| [Goodcall](https://www.goodcall.com/pricing) | Small-business AI answering and appointment handling | Starter $79/month for 100 unique customers; overages per customer | Buyers compare predictability and setup burden, not just source availability |
| [Retell AI](https://www.retellai.com/pricing) | Voice-agent platform with booking and transfer features | Published voice-agent range $0.07–$0.31/minute; configuration affects cost | Platform alternative for integrators who want managed voice operations |
| [Vapi](https://vapi.ai/pricing) | Developer voice platform, inbound/outbound calls and scheduling templates | Usage-based hosting plus transcriber/model/voice/telephony components | An SDK or template is a building block, not the whole application |

See the individual quick profiles in this directory. Prices do not establish equivalent capabilities, all-in costs, data residency, or contractual terms. Vendor safety and customer-result statements were not independently validated or adopted as our own evidence.

## Closest public applications and workflow examples

Dates below are latest default-branch commit dates, not last pushes to any branch. Release tags are the latest release returned by GitHub, not an endorsement of stability.

| Repository | License evidence | Relevant documented scope | Maintenance snapshot / caution |
|---|---|---|---|
| [LobbyStack](https://github.com/lobbystack/lobbystack) | MIT file | Self-hosted receptionist, Google booking/changes, human transfer | Commit Nov 13, 2026; release v1.0.0. One of the closest product references |
| [DeskRoute](https://github.com/PrabhatMattoo/DeskRoute) | AGPL-3.0 file | LiveKit calls, Google Calendar, staff escalation/dashboard, booking recheck | Commit Sep 18, 2026; no release returned. Controls already feature in its positioning |
| [Frontdesk.ai](https://github.com/Sainigurnoor511/frontdesk-ai) | Apache-2.0 file | Multi-business receptionist, site-derived knowledge, calendar booking, CRM-lite | Commit Oct 13, 2026; no release returned. Very close to the broad product description |
| [VoiceDesk](https://github.com/opentoolsorg/voicedesk) | MIT file | White-label receptionist, industry presets, zero-key dashboard, voice worker | Commit Oct 30, 2026; no release returned. Keyless dashboard is distinct from free live voice |
| [AIReceptionist](https://github.com/kirklandsig/AIReceptionist) | AGPL-3.0 file | Self-hosted phone agent using OpenAI Realtime | Commit Sep 16, 2026; release v0.2.0. Inspect actual deployment requirements |
| [WhatsApp receptionist](https://github.com/Hiberius/whatsapp-receptionist) | MIT file | WhatsApp messages/voice notes, Google Calendar, escalation, multi-tenant starter | Commit Sep 8, 2026; release v0.2.1. An asynchronous channel alternative |
| [Polyglot booking agent](https://github.com/abiotov/polyglot-booking-agent) | MIT file | CalDAV scheduling, phone/WebRTC/Telegram, French/English switching | Commit Jul 16, 2026; no release returned. Useful calendar/language reference |
| [AgentCare](https://github.com/irfanalidv/AgentCare) | MIT file | Healthcare front-desk and coordination workflow framework | Commit Nov 1, 2026; release v0.3.1. A workflow reference, not established buyer adoption |
| [Healthcare-AI-Voice-agent](https://github.com/theaifutureguy/Healthcare-AI-Voice-agent) | MIT file | Healthcare voice assistant, specialist mapping and booking | Commit Jun 23, 2025; no release returned. Older example; clinical claims are not validation |
| [Hearthline](https://github.com/codewithmuh/hearthline) | AGPL-3.0 file | Home-service front desk, calls/SMS, quotes and dispatch | Commit Oct 26, 2026; release v1.0.0. Description says MIT, but the license endpoint returns AGPL |
| [Aiva](https://github.com/7XLabs/Aiva) | MIT file | Calls, booking, orders and multilingual receptionist | Commit Jul 17, 2026; no release returned. Review as an app example |
| [Community-center receptionist](https://github.com/fixie-ai/community-center-receptionist) | Apache-2.0 file | Voice receptionist demonstration | Commit Jan 30, 2025; no release returned. Reference implementation, not a maintained product assumption |
| [Openclinic](https://github.com/hunainasif/openclinic) | Not established: MIT badge, but license endpoint 404 and no root license file | Healthcare voice receptionist and appointment booking | Commit Jul 5, 2026. Public source; do not count as verified licensed reuse |
| [Clinic voice agent](https://github.com/nikhilreddy00/clinic-voice-agent) | Not established: license endpoint 404 | Pipecat-based clinic phone booking example | Commit Sep 7, 2026. Stated performance/deployment claims were not tested |

Actual license files take precedence over search snippets and badges in this research. The license column describes the checked repository component, not its dependencies, model weights, cloud services or every integration. Do not copy code into this MIT project without checking the relevant files and obligations.

## Frameworks and adjacent systems

| Project | What it supplies | License / scope caveat | Recommended relationship |
|---|---|---|---|
| [LiveKit Agents](https://github.com/livekit/agents) | Realtime agent runtime, provider integrations and agent tests | Apache-2.0 repository; related hosted services/models have separate terms | Best first voice-infrastructure reference because we already use LiveKit; compare one vertical slice before migration |
| [Pipecat](https://github.com/pipecat-ai/pipecat) | Voice pipelines, transports and reservation-flow examples | BSD-2-Clause repository | Alternative runtime reference; preserve our consent and persistence behavior in any experiment |
| [Bolna](https://github.com/bolna-ai/bolna) | Voice orchestration and provider/telephony configuration | MIT core; README explicitly says hosted APIs and no-code UI are closed source | Strong boundary lesson: document precisely what we ship versus external services |
| [TEN Framework](https://github.com/TEN-framework/ten-framework/blob/main/LICENSE) | Realtime conversational-agent framework | LICENSE adds deployment/competition restrictions to Apache text; GitHub reports NOASSERTION | Do not describe as plain Apache-2.0 or make it a default dependency without review |
| [Ultravox](https://github.com/fixie-ai/ultravox) | Speech-aware model code and model experimentation | MIT code; inspect the chosen weights/base-model terms separately | Research option, not a drop-in front-desk application |
| [Medplum](https://github.com/medplum/medplum) | FHIR application platform and identity/workflow foundations | Apache-2.0 repository | Integration and clinical-platform reference, not something to rebuild |
| [OpenEMR](https://github.com/openemr/openemr) | EHR, practice management and scheduling | GPL-3.0 repository | External integration target and workflow reference |
| [Cal.diy](https://github.com/calcom/cal.diy) | Self-hosted scheduling | MIT; README recommends personal/non-production use | Scheduling reference with explicit limits. GitHub redirected the requested `calcom/cal.com` repository to this repository during collection |

## What is defensible today

Our implementation has code-owned confirmation, identity checks, temporary holds, deterministic write verification, durable workflows, revision-bound approvals, escalation receipts, a public connector contract and a provider-free synthetic rehearsal. These are useful developer-facing assets. See [README](../README.md), [operations](../docs/operations.md), [SDK](../backend/connector_sdk/README.md) and [pilot evidence](../docs/pilot-rehearsal.md).

They do not establish that competitors lack controls, that our controls are stronger, or that we are ready for a clinical deployment. Assort explicitly describes deterministic scheduling, DeskRoute describes rechecks, and LiveKit/Pipecat have testing infrastructure. Differentiate by publishing a runnable evidence set that makes the exact guarantees and failure states inspectable.

The launch story should be: discover an opening → read it back → get a later confirmation → commit and verify → request staff help when needed → resume durable state after restart. Show failed/uncertain outcomes as clearly as the happy path.

## December 20 update

A repeat search on December 20, 2026 found projects the November sample missed or that started since.
Star counts and dates were read from GitHub that day. None was installed or run.

| Repository | License | What it documents | Snapshot |
|---|---|---|---|
| [openfrontdesk](https://github.com/joaquindegroote/openfrontdesk) | MIT | Chat front desk; proposed changes pass rules and a model judge before the booking system; verified identity; staff inbox; published eval tables from simulated customers | Release v0.1.0 on Nov 2; 0 stars. Same name as this project's earlier name, which is why it was renamed |
| [Linedesk](https://github.com/linedesk/linedesk) | MIT | Phone receptionist with calendar booking and transfers; self-host or its cloud | Created Nov 11; 49 stars, 67 forks; release v0.2.21 on Dec 6 |
| [LobbyStack](https://github.com/lobbystack/lobbystack) | MIT | Now books through Google Calendar, Cal.com or Calendly and verifies callers before changes | 92 stars, 40 forks; pushed Dec 20 |
| [ai-voice-receptionist](https://github.com/codeROCK-IZZY/ai-voice-receptionist) | MIT | Clinic phone agent; a change needs a read-back and a yes in the caller's next words | Created Nov 12; 0 stars |
| [voice-receptionist](https://github.com/enxo7899/voice-receptionist) | MIT | Trades receptionist with rules in code and results on unseen calls | Created Nov 19; 0 stars |

Reading: confirmation rules in code are now common in new projects, so they do not set this one
apart alone. Calendar-native booking is standard among the projects with the most use, and this
project still treats Google Calendar as a mirror. Several projects publish measured results from
simulated calls on real models; this project publishes offline test counts only.

## What to do next

Follow the [90-day launch plan](../docs/open-source-launch-plan.md), starting with a reproducible developer preview and a narrow contribution backlog. Publish source before claiming vendor integration or clinical readiness. Prioritize calendar-source booking, onboarding and reusable adapter tests over additional agent roles or new business profiles.

The plan recommends a focused launch, a small maintainer team, voluntary design partners, and growth measured by repeated independent use and repeat contributors. It does not predict that publishing the repository will create a large project.
