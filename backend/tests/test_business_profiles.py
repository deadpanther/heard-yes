"""Business profiles retain the clinic behavior baseline and run the salon's consent, verification
and claim checks in its own words. Clinic branding was intentionally renamed."""

from pathlib import Path

from tests.profile_baseline import capture, dumps

BASELINE = Path(__file__).parent / "fixtures" / "clinic_baseline.json"


def test_clinic_profile_reproduces_the_pre_profile_baseline(tmp_path):
    """Match the pre-profile capture with only the approved brand and synthetic email substitutions."""
    assert dumps(capture(tmp_path)) + "\n" == BASELINE.read_text()
