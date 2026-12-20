# Healthcare agent ecosystem research

For the November 13, 2026 review of commercial front-desk products and 22 GitHub
repositories, see the [market comparison](../competitor-profiles/_summary.md) and
[open-source launch plan](open-source-launch-plan.md). This older document focuses
on healthcare infrastructure and clinical-workflow references.

Reviewed November 6, 2026 using project repositories, official documentation, and primary product pages. Recommendations below are architectural judgments for this repository, not results of a deployment benchmark or clinical validation. Re-check licenses, supported versions, security policies, and hosted-service terms before adopting code.

## Open-source projects worth studying

| Project | Verified license scope | What it contributes | Recommended use here |
|---|---|---|---|
| [Medplum](https://github.com/medplum/medplum) | Apache-2.0 repository | FHIR-oriented healthcare application platform; its [Bots documentation](https://www.medplum.com/docs/bots) covers workflow automation | Strongest healthcare platform reference. Study tasks, permissions, questionnaires, and clinical workflow patterns; evaluate as an optional FHIR backend rather than rewriting our application immediately |
| [OpenEMR](https://github.com/openemr/openemr) | GPL-3.0 repository | EHR and practice management including scheduling and billing | Integration target and real-world workflow reference. Review license obligations before copying or combining code with our MIT project |
| [HAPI FHIR](https://github.com/hapifhir/hapi-fhir) | Apache-2.0 | Java FHIR client/server tooling | Run a local server for interoperability tests. It does not by itself implement every clinic's booking business rules |
| [Synthea](https://github.com/synthetichealth/synthea) | Apache-2.0 | Synthetic patient simulation and health records | Generate broader test data; validate imports and edge cases without real PHI. Synthetic records are not a clinical validation dataset by default |
| [LiveKit Agents](https://github.com/livekit/agents) | Apache-2.0 framework; turn-detection models have separate terms | Voice-agent lifecycle, provider integrations, and realtime application patterns | Closest voice reference because we already use LiveKit. Test one vertical slice before migrating our custom bridge and preserving its consent/interruption behavior |
| [Pipecat](https://github.com/pipecat-ai/pipecat) | BSD-2-Clause | Realtime voice/multimodal pipelines and provider/transport integrations | Alternative voice framework and design reference. Do not run a second voice framework in production without a clear need |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT repository | Stateful agent orchestration with persistence and human intervention | Evaluate if agent branching becomes difficult to maintain. Do not assume migration improves clinical safety |
| [Temporal](https://github.com/temporalio/temporal) | MIT server repository | Durable business workflows and retries | Evaluate for multi-day follow-ups and human approvals. Its [AI documentation](https://docs.temporal.io/ai) illustrates recovery and human waits; external effects still need idempotency/reconciliation |
| [Activepieces](https://github.com/activepieces/activepieces) | Community edition MIT; enterprise features commercial | Connector and workflow automation ecosystem, including MCP integrations | Study connector packaging and authentication. Copy only code whose actual license permits the intended reuse; PHI handling requires an independent review |
| [MedGemma](https://github.com/google-health/medgemma) | Repository code Apache-2.0; model weights use the Health AI Developer Foundations License | Medical text/image model experimentation | Research track for a clinician-facing summarization evaluation, not an autonomous prescriber. Google's [model card](https://developers.google.com/health-ai-developer-foundations/medgemma/model-card-v1) describes limitations and intended-use restrictions |

The license column describes the referenced component, not every dependency, hosted feature, model, dataset, or third-party integration. Preserve applicable licenses and notices. Our MIT license does not relicense upstream work. Confirm the chosen revision before redistribution.

## Commercial products to learn from

| Product | Primary source and observed focus | Product lesson for us |
|---|---|---|
| Nabla | Its [official product introduction](https://help.nabla.com/en/articles/781954) describes ambient clinical documentation | Design clinician review and editing as a first-class workflow; distinguish encounter documentation from patient-facing advice |
| Suki | Its [official product page](https://www.suki.ai/) presents documentation, patient instructions, and order-related workflows | Keep source evidence and clinician review close to the proposed EHR action |

These are commercial product references. Their marketing descriptions are not independent safety evidence, open-source code grants, or proof that our application can perform the same clinical functions. This project is independent of these vendors.

## Medication and interoperability references

- [FHIR R4 MedicationRequest](https://hl7.org/fhir/R4/medicationrequest.html) defines the resource model for medication requests/orders. EHR resource creation and pharmacy transmission are separate concerns.
- [Medplum/DoseSpot](https://www.medplum.com/docs/integration/dosespot) illustrates prescriber enrollment and delegated assistance. The [integration guide](https://www.medplum.com/docs/integration/dosespot/getting-started) labels the feature premium. Contracts and vendor approval are dependencies, not code we inherit by installing Medplum.
- [RxNorm](https://www.nlm.nih.gov/research/umls/rxnorm/index.html) supplies medication terminology. The [RxNav FAQ](https://lhncbc.nlm.nih.gov/RxNav/information/FAQs.html) says drug-interaction features were discontinued in January 2024. Do not design a new interaction checker around that retired service.
- [DailyMed services](https://www.dailymed.nlm.nih.gov/dailymed/app-support-web-services.cfm) expose structured label information. Retrieve source/version details and validate freshness; do not treat labels as a complete patient-specific safety engine.
- [CDS Hooks](https://cds-hooks.hl7.org/) is a standards-based integration point for decision support in supported EHR workflows. Availability and supported hooks must be established with the chosen EHR.
- [SMART App Launch](https://hl7.org/fhir/smart-app-launch/) is relevant when embedding an authenticated clinician application into an EHR. The current backend-service authorization path is not the same as individual clinician launch context.

## Reuse strategy

Adopt selectively:

1. Use HAPI FHIR and Synthea for the next development sandbox.
2. Study Medplum's tasks, permissions, and eRx integration patterns for the clinician workbench.
3. Compare LiveKit Agents with the existing bridge in one measured experiment. Keep Pipecat as an alternative, not another mandatory dependency.
4. Build a small internal connector contract first. Use Activepieces as a packaging reference and MCP as an optional transport.
5. Add a durable workflow engine when approval waits, timers, and recovery justify its operational cost. Compare Temporal for business tasks with LangGraph for agent-state complexity rather than treating them as interchangeable.
6. Keep medical foundation models in a separately validated research track. Do not use benchmark performance or "medical" naming as permission to issue treatment recommendations.

The first deliverable should be an intake-to-scheduling-to-consented-reminder workflow with an assigned staff fallback. It creates a useful public reference project without making a prescribing claim.
