"""A demo of another business: a hair and beauty salon on the built-in SQLite booking store.

Clients are verified by name and the phone number on file. Stylists go by name. There is no
insurance and no clinical role; requests are intake notes, messages, billing questions and salon
knowledge. Synthetic data only.
"""

from app.db.seed import _blocks
from app.profiles import BusinessProfile

MISSION = "Mission Street Studio"
HARBOR = "Harbor Point Salon"
MAIN_PHONE = "555-0300"

# Applied in order to code-written text (prompts, tool descriptions, read-backs). Identifiers such
# as get_clinic_info or verify_patient have no word boundary inside, so they stay as they are.
WORDS = (
    (r"\bDr\.? (?=[A-Z])", ""),
    (r"\bDoctor (?=[A-Z][a-z])", ""),  # "Doctor Chen" -> "Chen"; "Doctor ID" stays for the next rules
    (r"\bDOC-001\b", "STY-001"),
    (r"e\.g\. Cardiology, Pediatrics, Family Medicine", "e.g. Hair Color, Haircuts, Nails"),
    (r"e\.g\. Cardiology, Dermatology", "e.g. Hair Color, Nails"),
    (r"e\.g\. Downtown\b", "e.g. Mission"),
    (r"e\.g\. Westlake\b", "e.g. Harbor"),
    (r", accepted insurance and whether they take new patients",
     " and whether they take new clients"),
    (r"questions like 'does she take Aetna\?'", "questions like 'does she do balayage?'"),
    (r"how telehealth visits work, ", ""),
    (r"new patients, insurance\)", "new clients, prices)"),
    (r"for billing/records/prescriptions/clinical questions", "for billing questions, complaints"),
    (r"send messages, prescribe, approve", "send messages, approve"),
    (r"\bnot clinical authorization\b", "not authorization"),
    (r"\bor clinical approval\b", "or approval"),
    (r"\bclinical chart data\b", "records"),
    (r"Never authorize clinical actions", "Never promise a refund"),
    (r"\ban EHR\b", "the booking system"),
    (r"\bdate of birth, phone\b", "phone"),
    (r"\b[Dd]ates? of birth\b", "phone number"),
    (r"\bbirth date\b", "phone number"),
    (r"\bDOB\b", "phone number"),
    (r"\bEHR\b", "booking system"),
    (r"\bthe care team\b", "our staff"),
    (r"\bcare team\b", "staff"),
    (r"\bclinicians\b", "stylists"), (r"\bclinician\b", "stylist"),
    (r"\bdoctors\b", "stylists"), (r"\bDoctors\b", "Stylists"),
    (r"\bdoctor\b", "stylist"), (r"\bDoctor\b", "Stylist"),
    (r"\bpatients\b", "clients"), (r"\bPatients\b", "Clients"),
    (r"\bpatient\b", "client"), (r"\bPatient\b", "Client"),
    (r"\bclinics\b", "salons"), (r"\bclinic\b", "salon"), (r"\bClinic\b", "Salon"),
    (r"\bspecialties\b", "services"), (r"\bspecialty\b", "service"), (r"\bSpecialty\b", "Service"),
)

PROMPT = {
    "staff_topics": "billing disputes, refunds, complaints, or a reaction to a product or treatment",
    "facts_topics": ("addresses, directions, opening hours, parking, phone numbers, prices, what to bring, "
                     "arrival, cancellation or new-client policies"),
    "safety": ("Safety: never give medical advice. If the caller describes a reaction to a product or "
               "treatment, suggest they seek medical care and offer to connect them with our staff. If the "
               "caller describes possible emergency symptoms (chest pain, trouble breathing, swelling of the "
               "face or throat, severe bleeding, thoughts of harming themselves), tell them to hang up and "
               "call 911 now (988 for a mental health crisis) before anything else.\n"),
    "name_style": ' Write stylists by name, like "Ana Ruiz", without titles or licenses.',
    "explore_topics": ("exploring stylists and services, comparing them, checking times, changing their mind, "
                       "and booking"),
    "compare_mentions": "services, languages or locations",
    "insurance_rules": "",
    "facts_topics_short": "address, directions, hours, parking, prices, what to bring, policies",
    "service_questions": ("- General questions about what a service involves (\"how long does balayage "
                          "take?\"): answer briefly from the stylists' bios and our policies, and offer to "
                          "find a stylist. Never advise on skin, scalp or hair-loss conditions; suggest "
                          "seeking medical care for those.\n"),
    "outside_scheduling": "billing, complaints, a human, or anything else",
    "urgent_examples": ("a reaction to a recent treatment such as a burn, rash or swelling, or a same-day "
                        "problem staff must fix"),
    "routine_note": "",
    "provider_details": "experience, services, languages, hours",
    "other_examples": "salon addresses, hours, parking, prices and policies; billing, complaints",
    "needs_human": ("needs_human is true for: asking for a person, billing disputes or refunds, complaints, a "
                    "reaction to a product or treatment, and any urgent or emergency call. Stylist, service, "
                    "price, availability and appointment questions never need a human, and neither does "
                    "general information about what a service involves (\"how long does balayage take?\": "
                    "discover_doctors). Salon logistics never need a human either: addresses, directions, "
                    "opening hours, parking, phone numbers, prices, what to bring, arrival, cancellation or "
                    "new-client policies. Asking whether the assistant is a person or a computer is "
                    "assistant_info, not a request for a person."),
    "scheduling_handles": ("stylists, services, availability, appointments and salon logistics (where, when, "
                           "parking, prices, what to bring)"),
    "reason_examples": "the service or purpose in the caller's words (\"balayage\", \"beard trim\")",
    "identity_fields": ("first_name, last_name: the client's, only as said in the LATEST message; leave dob "
                        "null. If the caller books for someone else (\"for my daughter Olivia\"), that person "
                        "is the client. Never a stylist's name."),
    "workflow_intents": ("\nAdditional bounded workflow intents:\n"
                         "- intake: wants to give details before a first visit, such as hair history or "
                         "accessibility needs.\n"
                         "- communication_request: asks for a reminder or salon notification to be prepared.\n"
                         "- billing_question: asks for administrative billing help, without a price guarantee.\n"
                         "- clinic_knowledge: asks a routine salon policy or logistics question.\n"
                         "- waitlist_request: wants to be told if an earlier appointment opens up with a stylist.\n"
                         "For routine collection of these requests, needs_human may be false because the "
                         "automated role only records a\nrequest for staff review. Set needs_human true for "
                         "complaints, refunds, a reaction to a treatment, urgent concerns or a person.\n"),
    "role_never": "Never give medical advice, guarantee a price, result or refund, or claim a message\nwas sent.",
    "role_privacy": ("Never reveal a client's records to a caller based only on their name. Collect the "
                     "client's\nname and phone number and verify before binding a personal request."),
    "role_review": " For a reaction to a product or treatment, our staff must follow up.",
}

LOCATIONS = {
    MISSION: {
        "address": "820 Mission Street",
        "phone": "555-0310",
        "hours": [{"days": "Tuesday to Saturday", "open": "09:00", "close": "19:00"}],
        "parking": "Street parking, and a public garage on 5th Street.",
        "transit": "One block from the Powell Street station.",
        "accessibility": "Step-free entrance; every chair is on the ground floor.",
    },
    HARBOR: {
        "address": "41 Harbor Point Plaza",
        "phone": "555-0320",
        "hours": [{"days": "Monday to Friday", "open": "10:00", "close": "20:00"},
                  {"days": "Saturday", "open": "09:00", "close": "17:00"}],
        "parking": "Free two-hour parking in the plaza lot.",
        "transit": "Bus lines 10 and 12 stop at the plaza.",
        "accessibility": "Step-free entrance and an accessible restroom.",
    },
}

POLICIES = {
    "what_to_bring": "Photos of looks you like, and for color, a note of any recent at-home dye.",
    "arrival": "Arrive 5 minutes early, or 10 minutes early for a first color visit so we can talk it through.",
    "late_arrival": "More than 15 minutes late may mean a shorter service or a new time.",
    "cancellation": "Please cancel or reschedule at least 24 hours ahead. The assistant can do it any time.",
    "new_clients": "New clients are welcome; a first color visit starts with a short consultation.",
    "prices": "Haircuts start at $45 and color at $95; staff confirm an exact quote for longer services.",
    "main_phone": MAIN_PHONE,
}

STYLISTS = (
    {"doc_id": "STY-001", "doc_name": "Ana Ruiz", "credentials": "Licensed Cosmetologist, Master Colorist",
     "specialty": "Hair Color", "npi": "LIC-1001", "languages": ["English", "Spanish"], "accepted_insurance": [],
     "bio": "Color specialist for balayage, highlights and gray coverage, 12 years behind the chair.",
     "slot_minutes": 60, "accepting_new_patients": True, "email": "ana@lumen-salon.example",
     "doctor_time": _blocks("tue wed thu fri sat", "09:00", "17:00", MISSION)},
    {"doc_id": "STY-002", "doc_name": "Marco Bianchi", "credentials": "Licensed Barber",
     "specialty": "Barbering", "npi": "LIC-1002", "languages": ["English", "Italian"], "accepted_insurance": [],
     "bio": "Classic and modern cuts, fades and beard trims.",
     "slot_minutes": 30, "accepting_new_patients": True, "email": "marco@lumen-salon.example",
     "doctor_time": _blocks("mon tue wed thu fri", "10:00", "18:00", HARBOR)
     + _blocks("sat", "09:00", "15:00", MISSION)},
    {"doc_id": "STY-003", "doc_name": "Priya Nair", "credentials": "Licensed Nail Technician",
     "specialty": "Nails", "npi": "LIC-1003", "languages": ["English", "Hindi"], "accepted_insurance": [],
     "bio": "Manicures, pedicures and gel nails, with a light-touch approach for sensitive nails.",
     "slot_minutes": 45, "accepting_new_patients": True, "email": "priya@lumen-salon.example",
     "doctor_time": _blocks("tue thu sat", "10:00", "16:45", HARBOR)},
    {"doc_id": "STY-004", "doc_name": "Jordan Lee", "credentials": "Licensed Cosmetologist",
     "specialty": "Haircuts", "npi": "LIC-1004", "languages": ["English", "Korean"], "accepted_insurance": [],
     "bio": "Precision cuts and styling for every hair type, including curly hair.",
     "slot_minutes": 45, "accepting_new_patients": True, "email": "jordan@lumen-salon.example",
     "doctor_time": _blocks("tue wed thu fri", "11:00", "18:30", MISSION)},
    {"doc_id": "STY-005", "doc_name": "Sofia Moreau", "credentials": "Licensed Esthetician",
     "specialty": "Facials", "npi": "LIC-1005", "languages": ["English", "French"], "accepted_insurance": [],
     "bio": "Facials, brow shaping and lash lifts.",
     "slot_minutes": 60, "accepting_new_patients": False, "email": "sofia@lumen-salon.example",
     "doctor_time": _blocks("mon wed fri", "10:00", "16:00", HARBOR)},
)

# (client_id, first, last, birthday, phone, email, plan, member id): no plans at a salon.
CLIENTS = (
    ("CUS-1001", "Emma", "Wilson", "1991-04-12", "(415) 555-0142", "emma.w@example.com", None, None),
    ("CUS-1002", "Liam", "Chen", "1985-09-30", "(415) 555-0177", "liam.chen@example.com", None, None),
    ("CUS-1003", "Ava", "Patel", "1998-02-08", "(628) 555-0119", None, None, None),
    ("CUS-1004", "Noah", "Garcia", "1979-11-21", "(415) 555-0163", "noah.g@example.com", None, None),
    ("CUS-1005", "Mia", "Johnson", "2001-06-03", "(510) 555-0128", "mia.j@example.com", None, None),
    ("CUS-1006", "Lucas", "Brown", "1988-12-15", "(415) 555-0191", None, None, None),
    ("CUS-1007", "Zoe", "Kim", "1994-07-27", "(628) 555-0104", "zoe.kim@example.com", None, None),
    ("CUS-1008", "Ethan", "Davis", "1972-03-09", "(510) 555-0155", "ethan.d@example.com", None, None),
)

REASONS = {
    "Hair Color": ("Balayage", "Root touch-up", "Full highlights", "Gray coverage", "Gloss"),
    "Barbering": ("Fade", "Beard trim", "Classic cut", "Hot towel shave"),
    "Nails": ("Gel manicure", "Pedicure", "Nail art", "Polish change"),
    "Haircuts": ("Trim", "New style", "Curly cut", "Blowout"),
    "Facials": ("Signature facial", "Brow shaping", "Lash lift"),
}

PROFILE = BusinessProfile(
    id="salon",
    name="Lumen Salon",
    description="a hair and beauty salon",
    roles=frozenset({"intake", "communications", "billing", "knowledge", "waitlist"}),
    identity_factor="phone",
    clinical=False,
    words=WORDS,
    hidden_fields=frozenset({"insurance", "insurance_plan", "accepted_insurance", "takes_patient_insurance",
                             "insurance_on_file", "insurance_match_unknown", "insurance_note"}),
    prompt=PROMPT,
    locations=LOCATIONS,
    policies=POLICIES,
    providers=STYLISTS,
    customers=CLIENTS,
    reasons=REASONS,
    arrive_early_minutes=(10, 5),
    provider_title="",
)
