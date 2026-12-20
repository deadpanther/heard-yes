"""Clinic facts the assistant may state: locations, hours, parking, visit prep and policies.

Mock data, like app.db.seed. Opening hours cover every doctor's schedule at that location.
Hours are 24h HH:MM so the tool can register them as times the caller may hear (verifier).
ponytail: a static dict; move it to a DB table when staff need to edit it without a deploy.
"""

from app.agent.tools.base import ToolError
from app.db.seed import DOWNTOWN, NORTHSIDE, TELEHEALTH, WESTLAKE

MAIN_PHONE = "555-0100"
ARRIVE_EARLY_MINUTES = (15, 10)  # first visit with a doctor, any other visit

LOCATIONS: dict[str, dict] = {
    DOWNTOWN: {
        "address": "1200 Market Street, Suite 300",
        "phone": "555-0120",
        "hours": [{"days": "Monday to Friday", "open": "08:00", "close": "18:00"}],
        "parking": "Garage on 12th Street; the front desk validates two hours of free parking.",
        "transit": "Two blocks from the Market Street light rail station.",
        "accessibility": "Step-free entrance and elevators to every floor.",
    },
    NORTHSIDE: {
        "address": "455 Oak Ridge Road",
        "phone": "555-0130",
        "hours": [{"days": "Monday to Friday", "open": "08:00", "close": "19:00"}],
        "parking": "Free surface lot in front of the building.",
        "transit": "Bus route 14 stops at the main entrance.",
        "accessibility": "Single-story building with a step-free entrance.",
    },
    WESTLAKE: {
        "address": "78 Lakeview Drive, Building B",
        "phone": "555-0140",
        "hours": [{"days": "Monday to Friday", "open": "08:00", "close": "17:00"},
                  {"days": "Saturday", "open": "09:00", "close": "13:00"}],
        "parking": "Free parking in the pavilion lot; accessible spaces next to Building B.",
        "transit": "Bus route 6 stops on Lakeview Drive, a short walk away.",
        "accessibility": "Step-free entrance and an elevator in Building B.",
    },
    TELEHEALTH: {
        "address": "Video visit, no office to travel to.",
        "phone": MAIN_PHONE,
        "hours": [{"days": "Monday to Friday", "open": "12:00", "close": "18:00"}],
        "how_to_join": "A video link is sent by text message and email the day before. Join from a phone or "
                       "computer with a camera about five minutes early.",
    },
}

POLICIES = {
    "what_to_bring": "A photo ID, your insurance card, a list of the medicines you take, and any referral.",
    "arrival": f"Arrive {ARRIVE_EARLY_MINUTES[0]} minutes early for a first visit with a doctor, otherwise "
               f"{ARRIVE_EARLY_MINUTES[1]} minutes early.",
    "late_arrival": "More than 15 minutes late may mean the visit has to be rescheduled.",
    "cancellation": "Please cancel or reschedule at least 24 hours ahead. The assistant can do it any time.",
    "new_patients": "Staff set up a new patient's record first; the assistant can connect the caller with them.",
    "insurance": "Accepted plans differ by doctor (see search_doctors). Costs, copays and bills: billing staff.",
    "main_phone": MAIN_PHONE,
}


def clinic_info(location: str | None = None) -> dict:
    """The configured business's locations matching `location` (part of a name, any case; None: all)
    plus its policies. The clinic's are LOCATIONS and POLICIES above."""
    from app.profiles import active
    locations, policies = active().locations, active().policies
    matches = {name: info for name, info in locations.items()
               if location is None or location.strip().lower() in name.lower()}
    if not matches:
        raise ToolError(f"No location matching '{location}'. Locations: {', '.join(locations)}.")
    return {"locations": [{"name": name, **info} for name, info in matches.items()], "policies": dict(policies)}


def visit_prep(location: str) -> str | None:
    """What a caller booked at `location` needs to know: how to join a video visit, or where to go and
    what to bring. None for a location not listed here."""
    from app.profiles import active
    info, policies = active().locations.get(location), active().policies
    if info is None:
        return None
    if "how_to_join" in info:
        return info["how_to_join"]
    return f"{location} is at {info['address']}. {policies['arrival']} Bring {policies['what_to_bring'][0].lower()}" \
        f"{policies['what_to_bring'][1:]}"


def hour_times(info: dict) -> list[str]:
    """Every opening and closing time in a clinic_info() result, as HH:MM."""
    return [t for loc in info["locations"] for h in loc["hours"] for t in (h["open"], h["close"])]
