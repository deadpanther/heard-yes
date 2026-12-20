"""Check the configured EHR connection: uv run python -m app.ehr.cli

Discovers SMART, gets a token, then reads the provider directory and a week of free slots for
one practitioner. Prints counts only: never patient data, tokens or identifiers.
"""

import sys
from datetime import timedelta

from app.core.checks import ehr_errors
from app.core.clock import clinic_now
from app.core.config import settings
from app.ehr import EhrError, ehr_from_settings


def main() -> int:
    if errors := ehr_errors(settings):
        print("Configuration:\n  " + "\n  ".join(errors))
        return 2
    print(f"EHR backend: {settings.ehr_backend}")
    ehr = None
    try:
        ehr = ehr_from_settings()
        auth = getattr(getattr(ehr, "client", None), "auth", None)
        if auth is not None:
            auth.token()
            print("SMART Backend Services: token endpoint discovered, access token issued")
        practitioners = ehr.practitioners()
        print(f"Practitioners: {len(practitioners)} ({len({p.specialty for p in practitioners})} specialties)")
        if practitioners:
            now = clinic_now()
            slots = ehr.free_slots(practitioners[0].id, now, now + timedelta(days=7))
            print(f"Free slots in the next 7 days for the first practitioner: {len(slots)}")
    except EhrError as e:
        print(f"Failed: {e}")
        return 1
    finally:
        if ehr is not None:
            ehr.close()
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
