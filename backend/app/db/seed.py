"""Deterministic mock EHR data. Appointments are generated relative to the seed date."""

import json
import random
import sqlite3
from datetime import date, timedelta

from app.core.clock import clinic_now
from app.services.scheduling import slots_for_day

DOWNTOWN = "Downtown Medical Center"
NORTHSIDE = "Northside Clinic"
WESTLAKE = "Westlake Health Pavilion"
TELEHEALTH = "Telehealth"

PAST_DAYS = 7
FUTURE_DAYS = 21
BOOKING_RATE = 0.45  # share of schedule slots that get an appointment


def _blocks(days: str, start: str, end: str, location: str) -> list[dict]:
    return [{"day": d, "start": start, "end": end, "location": location} for d in days.split()]


DOCTORS = [
    {
        "doc_id": "DOC-001", "doc_name": "Sarah Chen", "credentials": "MD, FACC",
        "specialty": "Cardiology", "npi": "1487650123", "languages": ["English", "Mandarin"],
        "accepted_insurance": ['Aetna', 'Blue Cross', 'Medicare', 'UnitedHealthcare'],
        "bio": 'Cardiologist focused on heart rhythm problems and preventive heart care, 15 years in practice.',
        "slot_minutes": 30, "accepting_new_patients": True,
        "doctor_time": _blocks("mon wed", "09:00", "12:00", DOWNTOWN)
        + _blocks("mon wed", "13:00", "17:00", DOWNTOWN)
        + _blocks("fri", "08:00", "12:00", NORTHSIDE),
    },
    {
        "doc_id": "DOC-002", "doc_name": "James Okafor", "credentials": "MD",
        "specialty": "Family Medicine", "npi": "1316987452", "languages": ["English", "Yoruba"],
        "accepted_insurance": ['Aetna', 'Blue Cross', 'Cigna', 'Medicaid', 'Medicare', 'UnitedHealthcare'],
        "bio": 'Family physician for adults and teens: checkups, chronic conditions like diabetes, and everyday illness.',
        "slot_minutes": 20, "accepting_new_patients": True,
        "doctor_time": _blocks("mon tue wed thu", "08:00", "16:00", NORTHSIDE),
    },
    {
        "doc_id": "DOC-003", "doc_name": "Priya Raman", "credentials": "DO, FAAP",
        "specialty": "Pediatrics", "npi": "1730245896", "languages": ["English", "Tamil", "Hindi"],
        "accepted_insurance": ['Aetna', 'Blue Cross', 'Medicaid', 'UnitedHealthcare'],
        "bio": 'Pediatrician caring for newborns through teens, with a special interest in asthma and allergies.',
        "slot_minutes": 30, "accepting_new_patients": True,
        "doctor_time": _blocks("tue thu", "09:00", "17:00", WESTLAKE)
        + _blocks("sat", "09:00", "13:00", WESTLAKE),
    },
    {
        "doc_id": "DOC-004", "doc_name": "Michael Torres", "credentials": "MD, PhD",
        "specialty": "Neurology", "npi": "1952384710", "languages": ["English", "Spanish"],
        "accepted_insurance": ['Blue Cross', 'Medicare'],
        "bio": 'Neurologist and researcher specializing in migraine, epilepsy and memory disorders.',
        "slot_minutes": 60, "accepting_new_patients": False,
        "doctor_time": _blocks("tue thu", "10:00", "18:00", DOWNTOWN),
    },
    {
        "doc_id": "DOC-005", "doc_name": "Emily Novak", "credentials": "MD, FAAD",
        "specialty": "Dermatology", "npi": "1093847562", "languages": ["English"],
        "accepted_insurance": ['Blue Cross', 'Cigna', 'UnitedHealthcare'],
        "bio": 'Dermatologist for skin checks, acne, eczema and mole evaluation, 10 years in practice.',
        "slot_minutes": 15, "accepting_new_patients": True,
        "doctor_time": _blocks("mon wed fri", "09:00", "15:00", WESTLAKE),
    },
    {
        "doc_id": "DOC-006", "doc_name": "Robert Hayes", "credentials": "MD, FAAOS",
        "specialty": "Orthopedic Surgery", "npi": "1568203947", "languages": ["English"],
        "accepted_insurance": ['Aetna', 'Cigna', 'Medicare', 'UnitedHealthcare'],
        "bio": 'Orthopedic surgeon for knee, hip and shoulder injuries and sports medicine.',
        "slot_minutes": 30, "accepting_new_patients": True,
        "doctor_time": _blocks("mon", "13:00", "17:00", DOWNTOWN)
        + _blocks("wed", "08:00", "12:00", WESTLAKE)
        + _blocks("fri", "08:00", "17:00", DOWNTOWN),
    },
    {
        "doc_id": "DOC-007", "doc_name": "Aisha Patel", "credentials": "MSN, FNP-BC",
        "specialty": "Family Medicine", "npi": "1629384057",
        "languages": ["English", "Gujarati", "Hindi"],
        "accepted_insurance": ['Aetna', 'Blue Cross', 'Cigna', 'Medicaid', 'Medicare'],
        "bio": 'Family nurse practitioner offering evening visits for checkups, refills and same-week sick visits.',
        "slot_minutes": 20, "accepting_new_patients": True,
        "doctor_time": _blocks("tue wed thu fri", "12:00", "19:00", NORTHSIDE),
    },
    {
        "doc_id": "DOC-008", "doc_name": "Daniel Kim", "credentials": "MD",
        "specialty": "Psychiatry", "npi": "1847302965", "languages": ["English", "Korean"],
        "accepted_insurance": ['Aetna', 'Cigna', 'UnitedHealthcare'],
        "bio": 'Psychiatrist providing telehealth visits for anxiety, depression and medication management.',
        "slot_minutes": 60, "accepting_new_patients": True,
        "doctor_time": _blocks("mon tue wed thu fri", "12:00", "18:00", TELEHEALTH),
    },
    {
        "doc_id": "DOC-009", "doc_name": "Laura Mendez", "credentials": "MD",
        "specialty": "Dermatology", "npi": "1702938465", "languages": ["English", "Spanish"],
        "accepted_insurance": ['Aetna', 'Blue Cross', 'Medicaid', 'Medicare'],
        "bio": 'Dermatologist for skin cancer screening, psoriasis and pediatric skin conditions.',
        "slot_minutes": 20, "accepting_new_patients": True,
        "doctor_time": _blocks("tue thu", "10:00", "16:00", DOWNTOWN)
        + _blocks("fri", "13:00", "18:00", NORTHSIDE),
    },
]

# (patient_id, first, last, dob, phone, email, insurance_provider, member_id)
PATIENTS = [
    ("PAT-1001", "Maria", "Gonzalez", "1978-03-14", "555-0101", "maria.g@example.com", "Aetna", "AET448812"),
    ("PAT-1002", "David", "Thompson", "1965-11-02", "555-0102", "dthompson@example.com", "Medicare", "MCR1A22B3"),
    ("PAT-1003", "Linh", "Nguyen", "1990-07-21", "555-0103", "linh.n@example.com", "Blue Cross", "BCX902311"),
    ("PAT-1004", "Robert", "Johnson", "1952-01-30", "555-0104", None, "Medicare", "MCR7F81K2"),
    ("PAT-1005", "Fatima", "Ali", "1986-09-09", "555-0105", "fatima.ali@example.com", "Cigna", "CIG330981"),
    ("PAT-1006", "Ethan", "Brooks", "2016-05-17", "555-0106", "brooks.family@example.com", "UnitedHealthcare", "UHC556120"),
    ("PAT-1007", "Olivia", "Martinez", "2019-12-03", "555-0107", "martinez.home@example.com", "Medicaid", "MCD771204"),
    ("PAT-1008", "Kwame", "Mensah", "1972-04-25", "555-0108", "kmensah@example.com", "Aetna", "AET119044"),
    ("PAT-1009", "Hannah", "Schmidt", "1998-08-12", "555-0109", "hannah.s@example.com", "Blue Cross", "BCX204876"),
    ("PAT-1010", "Raj", "Iyer", "1960-02-28", "555-0110", "raj.iyer@example.com", "Cigna", "CIG845502"),
    ("PAT-1011", "Grace", "O'Neill", "2012-10-19", "555-0111", "oneill.family@example.com", "Blue Cross", "BCX667013"),
    ("PAT-1012", "Carlos", "Rivera", "1983-06-06", "555-0112", None, None, None),
    ("PAT-1013", "Mei", "Watanabe", "1947-12-11", "555-0113", "mei.w@example.com", "Medicare", "MCR3D09Q7"),
    ("PAT-1014", "Noah", "Williams", "2021-03-27", "555-0114", "williams.fam@example.com", "UnitedHealthcare", "UHC990311"),
    ("PAT-1015", "Sophia", "Rossi", "1993-01-15", "555-0115", "sophia.rossi@example.com", "Aetna", "AET772650"),
]

REASONS = {
    "Cardiology": ["Chest pain follow-up", "Hypertension management", "Palpitations", "Post-stent check", "Echo results review"],
    "Family Medicine": ["Annual physical", "Cold and cough", "Diabetes follow-up", "Medication refill", "Flu shot", "Back pain"],
    "Pediatrics": ["Well-child visit", "Vaccinations", "Ear infection", "Fever", "Sports physical"],
    "Neurology": ["Migraine follow-up", "Numbness in hands", "Seizure medication review", "Memory concerns"],
    "Dermatology": ["Skin check", "Acne treatment", "Rash", "Mole evaluation", "Eczema follow-up"],
    "Orthopedic Surgery": ["Knee pain", "Post-op check", "Shoulder injury", "Fracture follow-up", "Hip pain"],
    "Psychiatry": ["Medication management", "Anxiety follow-up", "Initial evaluation", "Depression follow-up"],
}


def _age_on(dob: str, today: date) -> int:
    born = date.fromisoformat(dob)
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _status(is_past: bool, rng: random.Random) -> str:
    if is_past:
        return rng.choices(["completed", "no_show", "cancelled"], weights=[85, 8, 7])[0]
    return rng.choices(["scheduled", "cancelled"], weights=[90, 10])[0]


def _build_appointments(today: date, rng: random.Random) -> list[tuple]:
    from app.profiles import active
    profile = active()
    minors = [p[0] for p in profile.customers if _age_on(p[3], today) < 18]
    adults = [p[0] for p in profile.customers if _age_on(p[3], today) >= 18]
    busy: set[tuple[str, str]] = set()  # (patient_id, start) so no patient is double-booked
    rows = []
    for offset in range(-PAST_DAYS, FUTURE_DAYS + 1):
        day = today + timedelta(days=offset)
        for doc in profile.providers:
            pool = minors if doc["specialty"] == profile.minors_specialty else adults
            for slot in slots_for_day(doc["doctor_time"], doc["slot_minutes"], day):
                if rng.random() > BOOKING_RATE:
                    continue
                start = slot["start"].isoformat(timespec="minutes")
                free = [p for p in pool if (p, start) not in busy]
                if not free:
                    continue
                patient_id = rng.choice(free)
                busy.add((patient_id, start))
                created = slot["start"] - timedelta(days=rng.randint(1, 30), hours=rng.randint(0, 8))
                rows.append((
                    f"APT-{len(rows) + 1:05d}", patient_id, doc["doc_id"], start,
                    slot["end"].isoformat(timespec="minutes"), slot["location"],
                    rng.choice(profile.reasons[doc["specialty"]]), _status(day < today, rng),
                    created.isoformat(timespec="minutes"),
                ))
    return rows


DOCTOR_COLUMNS = (
    "doc_id, doc_name, credentials, specialty, npi, phone, email, languages, locations, "
    "doctor_time, slot_minutes, accepting_new_patients, accepted_insurance, bio"
)


def doctor_rows() -> list[tuple]:
    """The configured business's mock directory (the clinic's DOCTORS by default)."""
    from app.profiles import active
    return [
        (
            d["doc_id"], d["doc_name"], d["credentials"], d["specialty"], d["npi"],
            f"555-02{i:02d}", d.get("email") or f"{d['doc_name'].split()[-1].lower()}@meridian-health.example",
            json.dumps(d["languages"]),
            json.dumps(sorted({b["location"] for b in d["doctor_time"]})),
            json.dumps(d["doctor_time"]), d["slot_minutes"], int(d["accepting_new_patients"]),
            json.dumps(d["accepted_insurance"]), d["bio"],
        )
        for i, d in enumerate(active().providers, start=1)
    ]


def insert_doctors(conn: sqlite3.Connection, ignore_existing: bool = False) -> None:
    verb = "INSERT OR IGNORE" if ignore_existing else "INSERT"
    conn.executemany(
        f"{verb} INTO doctors ({DOCTOR_COLUMNS}) VALUES ({', '.join('?' * 14)})", doctor_rows()
    )


def seed(conn: sqlite3.Connection, today: date | None = None, seed_value: int = 42) -> None:
    from app.profiles import active
    today = today or clinic_now().date()
    rng = random.Random(seed_value)
    insert_doctors(conn)
    conn.executemany(
        "INSERT INTO patients (patient_id, first_name, last_name, dob, phone, email, "
        "insurance_provider, insurance_member_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        active().customers,
    )
    conn.executemany(
        "INSERT INTO appointments (app_id, patient_id, doc_id, start_time, end_time, location, "
        "reason, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        _build_appointments(today, rng),
    )
