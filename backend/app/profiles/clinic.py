"""The original product: a multi-specialty clinic (Meridian Health) on SQLite or HL7 FHIR.

Its words are the shared prompts' own, so reword() changes nothing, and its prompt sections are
the clinic sentences the prompts had before profiles existed (tests/fixtures/clinic_baseline.json).
"""

from app.agent.clinic import ARRIVE_EARLY_MINUTES, LOCATIONS, POLICIES
from app.agent.registry import AGENTS
from app.db.seed import DOCTORS, PATIENTS, REASONS
from app.profiles import BusinessProfile

PROMPT = {
    'staff_topics': ('billing, medical records, prescriptions, test results or clinical questions about '
        "the caller's own care"),
    'facts_topics': ('addresses, directions, opening hours, parking, phone numbers, what to bring, arrival, '
        'cancellation or new-patient policies, how telehealth works'),
    'safety': ('Safety: never give medical advice, diagnoses or medication guidance. If the caller '
        'describes possible emergency symptoms (chest pain, trouble breathing, stroke signs, '
        'severe bleeding, thoughts of harming themselves), tell them to hang up and call 911 '
        'now (988 for a mental health crisis) before anything else.\n'),
    'name_style': ' Write doctors as "Doctor Chen", never "Dr." and without credentials like MD.',
    'explore_topics': ('exploring doctors, comparing them, asking about insurance, checking times, changing '
        'their mind, and booking'),
    'compare_mentions': 'languages, locations or insurance',
    'insurance_rules': ('- Insurance ("does she take Aetna?"): answer from accepted_insurance in search_doctors '
        'results. For a verified patient, "my insurance" is insurance_on_file from verify_patient '
        '(takes_patient_insurance in search_doctors results). Directory fields may be null: '
        'null means unknown. When insurance_match_unknown is true, say acceptance needs staff '
        'confirmation. Never infer acceptance from an unknown field. No free slots does not '
        'mean the doctor is off when works_this_day is null. If prepare_booking returns insurance_note, '
        'mention it with the read-back; it never blocks the booking.\n'),
    'facts_topics_short': 'address, directions, hours, parking, what to bring, policies, how telehealth works',
    'service_questions': ('- General questions about what a specialty treats ("what does a neurologist help '
        'with?"): answer briefly in general terms (doctors\' bios help) and offer to find a '
        "doctor. That is not medical advice and needs no staff; never advise on the caller's "
        'own symptoms.\n'),
    'outside_scheduling': 'billing, records, medical questions, a human, or anything else',
    'urgent_examples': ('out of a critical medication, high fever in a child, quickly worsening symptoms, '
        'severe pain'),
    'routine_note': ', including booking about past symptoms',
    'provider_details': 'credentials, languages, insurance, hours',
    'other_examples': ('clinic addresses, hours, parking and policies; billing, refills, records, test results, '
        'medical questions'),
    'needs_human': ('needs_human is true for: asking for a person, billing, medical records, prescriptions '
        "or refills, test results, clinical questions about the caller's (or their family's) "
        'own health (symptoms, diagnoses, medications, results), complaints, and any urgent '
        'or emergency call. Doctor, insurance-acceptance, availability and appointment questions '
        'never need a human, and neither does general information about what a specialty or '
        'doctor treats ("what does a neurologist help with?": discover_doctors). Clinic logistics '
        'never need a human either: addresses, directions, opening hours, parking, phone numbers, '
        'what to bring, arrival, cancellation or new-patient policies, how telehealth works. '
        'Asking whether the assistant is a person or a computer is assistant_info, not a request '
        'for a person.'),
    'scheduling_handles': ('doctors, insurance acceptance, availability, appointments and clinic logistics (where, '
        'when, parking, what to bring)'),
    'reason_examples': ('the health concern or purpose in the caller\'s words ("eczema treatment", "annual '
        'physical")'),
    'identity_fields': ("first_name, last_name, dob: the patient's, only as said in the LATEST message. If "
        'the caller books for someone else ("for my daughter Olivia"), that person is the '
        "patient. Never a doctor's name."),
    'workflow_intents': ('\n'
        'Additional bounded workflow intents:\n'
        '- intake: wants to complete intake or provide questionnaire/accessibility information.\n'
        '- communication_request: asks for a reminder or clinic notification to be prepared.\n'
        '- refill_request: requests an existing medication refill to be sent for clinician '
        'review, not approval.\n'
        '- records_request: requests copies of records or a pre-visit review.\n'
        '- referral_request: asks for referral coordination or follow-up by the care team.\n'
        '- billing_question: asks for administrative billing help, without a coverage guarantee.\n'
        '- medication_review: asks to have the care team review their medication list, not '
        'to select or change treatment.\n'
        '- results_request: asks for a care-team review or explanation of results; never interpret '
        'them here.\n'
        '- monitoring_report: reports a measurement for the care team without requesting medical '
        'interpretation.\n'
        '- clinic_knowledge: asks a routine clinic policy/logistics question.\n'
        '- waitlist_request: wants to be told if an earlier appointment opens up with a doctor.\n'
        'For routine collection of these requests, needs_human may be false because the automated '
        'role only records a\n'
        'request for staff review. Do NOT treat recording a request as a clinical decision '
        'or completion. Set needs_human\n'
        'true for actual medical advice, treatment/dose changes, diagnosis, interpretation, '
        'urgent concerns or a person.\n'
        'The medication/refill roles cannot approve or issue prescriptions. Documentation '
        'and quality review are staff-only.\n'),
    'role_never': ('Never diagnose, select a medication or dose, change treatment, claim a prescription '
        'was authorized, or claim a message\n'
        'was sent.'),
    'role_privacy': ('Never expose clinical chart data to a caller based only on name and birth date matching. '
        "Collect the patient's\n"
        'name and birth date and verify before binding a personal request.'),
    'role_review': (' For medication, result or symptom decisions, the care\n'
        'team must review.'),
}

PROFILE = BusinessProfile(
    id="clinic",
    name="Meridian Health",
    description="a multi-specialty clinic",
    roles=frozenset(a.id for a in AGENTS),
    identity_factor="dob",
    clinical=True,
    words=(),
    hidden_fields=frozenset(),
    prompt=PROMPT,
    locations=LOCATIONS,
    policies=POLICIES,
    providers=tuple(DOCTORS),
    customers=tuple(PATIENTS),
    reasons={k: tuple(v) for k, v in REASONS.items()},
    minors_specialty="Pediatrics",
    arrive_early_minutes=ARRIVE_EARLY_MINUTES,
)
