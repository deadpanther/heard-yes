"""Shared construction for non-clinical front desks, with domain-specific reviewed content.

These starters schedule one staff resource at a time. Hospitality bookings are reservation-request
appointments, not table allocation; education bookings do not grant access to student records.
"""
from app.db.seed import _blocks
from app.profiles import BusinessProfile
from app.profiles.salon import WORDS, PROFILE as SALON

ROLES = frozenset({'intake', 'communications', 'billing', 'knowledge', 'waitlist'})


def service_profile(*, id: str, name: str, description: str, organization: str, contact: str,
                    worker: str, workers: str, booking: str, services: tuple[str, ...],
                    people: tuple[str, ...], location: str, address: str, days: str,
                    start: str, end: str, scope: str, escalation: str,
                    policies: dict[str, str], booking_notice: str) -> BusinessProfile:
    vocabulary = WORDS + (
        (r'\bstylists\b', workers), (r'\bStylists\b', workers.capitalize()),
        (r'\bstylist\b', worker), (r'\bStylist\b', worker.capitalize()),
        (r'\bclients\b', contact + 's'), (r'\bClients\b', contact.capitalize() + 's'),
        (r'\bclient\b', contact), (r'\bClient\b', contact.capitalize()),
        (r'\bsalons\b', organization + ' locations'), (r'\bsalon\b', organization),
        (r'\bSalon\b', organization.capitalize()),
        (r'\bSTY-001\b', id.upper() + '-001'),
        (r'Hair Color, Haircuts, Nails|Hair Color, Nails', ', '.join(services)),
        (r'does she do balayage\?', 'can they help with a visit?'),
        (r'\bMission\b', 'Main'), (r'\bHarbor\b', 'Main'),
    )
    facts = 'addresses, opening hours, accessibility, directions, visit preparation and published policies'
    guard = ('Do not collect payment card data, identity documents or sensitive records in chat. '
             'Only use approved facts. ' + scope)
    prompt = {
        'staff_topics': escalation,
        'facts_topics': facts,
        'safety': ('Safety: never give medical advice. For immediate danger, trouble breathing, severe bleeding '
                   'or a threat to safety, tell the caller to hang up and call 911 now '
                   '(988 for a mental health crisis). Escalate urgent concerns to staff. ' + guard + '\n'),
        'name_style': f' Write {workers} by name without medical titles.',
        'explore_topics': f"exploring {', '.join(services)}, comparing staff, checking times and arranging {booking}s",
        'compare_mentions': 'services, languages and locations',
        'insurance_rules': '',
        'facts_topics_short': facts,
        'service_questions': f'- Answer general questions from approved facts and staff bios. {guard}\n',
        'outside_scheduling': f'{escalation}, a person or anything outside the published booking scope',
        'urgent_examples': escalation,
        'routine_note': f' A booking is a {booking}. {scope}',
        'provider_details': 'role, services, languages and availability',
        'other_examples': facts + '; ' + escalation,
        'needs_human': (f'needs_human is true for a request for a person, {escalation}, or immediate danger. '
                        f'Routine questions about {facts} and available {booking}s do not need a human. '
                        'Do not treat a request for administrative information as an emergency.'),
        'scheduling_handles': f'{workers}, services, times, {booking}s and public logistics',
        'reason_examples': 'the purpose in the caller\'s own words, such as ' + ', '.join(services),
        'identity_fields': (f'first_name, last_name: the {contact}\'s, only as said in the latest message. '
                            f'Leave dob null. Verify the {contact}\'s name and phone number on file. '
                            'Do not use someone else\'s identity or assume a parent has access to records.'),
        'workflow_intents': ('\nAdditional bounded workflow intents:\n'
            '- intake: collect a minimal visit or reservation request for staff.\n'
            '- communication_request: prepare a consented administrative message.\n'
            '- billing_question: record a fee or billing question for staff.\n'
            '- clinic_knowledge: answer a public policy question from approved facts.\n'
            '- waitlist_request: request an earlier opening with one staff member.\n'
            'These roles only record requests. They cannot approve, make decisions or send messages. '
            + guard + '\n'),
        'role_never': guard + ' Never claim that an external message was sent without a receipt.',
        'role_privacy': (f'Verify the {contact}\'s own name and phone before attaching a request to their '
                         'record. This check grants no access to academic, financial or third-party records.'),
        'role_review': ' Staff must review requests outside routine booking and published information.',
    }
    providers = tuple({
        'doc_id': f'{id.upper()}-{i:03}', 'doc_name': person,
        'credentials': worker.capitalize(), 'specialty': service, 'npi': f'{id.upper()}-STAFF-{i}',
        'languages': ['English', 'Spanish'] if i == 1 else ['English'], 'accepted_insurance': [],
        'bio': f'{person} assists with {service.lower()}. {scope}', 'slot_minutes': 30,
        'accepting_new_patients': True, 'email': f'staff{i}@{id}.example',
        'doctor_time': _blocks(days, start, end, location),
    } for i, (service, person) in enumerate(zip(services, people, strict=True), 1))
    customers = (
        (f'{id.upper()}-CUS-1', 'Alex', 'Morgan', '1990-04-12', '(415) 555-0142', 'alex@example.com', None, None),
        (f'{id.upper()}-CUS-2', 'Sam', 'Rivera', '1985-09-30', '(415) 555-0177', 'sam@example.com', None, None),
        (f'{id.upper()}-CUS-3', 'Taylor', 'Reed', '1998-02-08', '(628) 555-0119', None, None, None),
    )
    return BusinessProfile(id=id, name=name, description=description, roles=ROLES, identity_factor='phone',
        clinical=False, words=vocabulary, hidden_fields=SALON.hidden_fields, prompt=prompt,
        locations={location: {'address': address, 'phone': '555-0400',
            'hours': [{'days': days, 'open': start, 'close': end}],
            'accessibility': 'Step-free entrance. Contact staff to discuss individual arrangements.'}},
        policies={'main_phone': '555-0400', 'booking_scope': scope,
                  'arrival': 'Check in with our staff at your appointment time.',
                  'what_to_bring': 'Your booking reference and any questions you want to discuss.', **policies},
        providers=providers, customers=customers, reasons={s: (s + ' request',) for s in services},
        provider_title='', booking_notice=booking_notice)
