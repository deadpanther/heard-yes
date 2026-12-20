from datetime import date

import pytest

from app.agent.normalize import cartesia_transcript, normalize_for_speech

TODAY = date(2026, 11, 4)

CASES = [
    ("10 Nov 2026", "Tuesday, the 10th of November."),
    ("Friday, 10 Nov 2026", "Tuesday, the 10th of November."),  # wrong weekday corrected
    ("2026-11-10T09:30", "Tuesday, the 10th of November at 9:30 AM."),
    ("Mon 2026-11-09 14:00", "Monday, the 9th of November at 2 PM."),
    ("Nov 10, 2026 at 14:00.", "Tuesday, the 10th of November at 2 PM."),
    ("on the 3rd of December", "on Thursday, the 3rd of December."),
    ("December 3rd works", "Thursday, the 3rd of December works."),
    ("Jan 5", "Tuesday, the 5th of January 2027."),  # past-looking date rolls to next year
    ("Open Dec 5-Dec 12.", "Open Saturday, the 5th of December to Saturday, the 12th of December."),
    ("free 09:00-11:30 and 14:00 – 15:00", "free 9 AM to 11:30 AM and 2 PM to 3 PM."),
    ("at 12:00 or 00:15.", "at 12 PM or 12:15 AM."),
    ("Come at 3pm or 9 a.m.", "Come at 3 PM or 9 AM."),
    ("See you at 2:30 p.m. Bye!", "See you at 2:30 PM. Bye!"),
    ("Is 2:30 PM okay?", "Is 2:30 PM okay?"),
    ("at 9 a.m. on Monday", "at 9 AM on Monday."),
    ("Dr. Sarah Chen, MD, FACC will see you", "Doctor Sarah Chen will see you."),
    ("Dr Parker and Dr. Michael Torres, MD, PhD", "Doctor Parker and Doctor Michael Torres."),
    ("Aisha Patel, MSN, FNP-BC", "Aisha Patel."),
    ("**Booked!**\n- Ticket ESC-0001 *confirmed* 🎉", "Booked! Ticket ESC-0001 confirmed."),
    ("Options:\n1. Monday\n2) Tuesday", "Options: Monday Tuesday."),
    ("You may 5 times", "You may 5 times."),  # lowercase "may" is a verb
    ("31 Nov", "31 Nov."),  # invalid date untouched
    ("Cardiology & Neurology", "Cardiology and Neurology."),
    ("", ""),
    ("You\u2019re booked. \u201cOkay\u201d", "You're booked. \"Okay\"."),
    ("Which one? Doctor Mendez has 3 PM. Which one? Doctor Mendez has 3 PM.", "Which one? Doctor Mendez has 3 PM."),
]


@pytest.mark.parametrize("raw,expected", CASES)
def test_normalize(raw, expected):
    assert normalize_for_speech(raw, TODAY) == expected


@pytest.mark.parametrize("raw,_", CASES)
def test_idempotent(raw, _):
    once = normalize_for_speech(raw, TODAY)
    assert normalize_for_speech(once, TODAY) == once


def test_year_kept_when_not_current():
    assert normalize_for_speech("2027-03-01", TODAY) == "Monday, the 1st of March 2027."


def test_cartesia_transcript_spells_ids_only():
    text = normalize_for_speech("Booked APT-00042 with Dr. Chen; ticket ESC-0001.", TODAY)
    assert text == "Booked APT-00042 with Doctor Chen; ticket ESC-0001."
    assert cartesia_transcript(text) == (
        "Booked <spell>APT 00042</spell> with Doctor Chen; ticket <spell>ESC 0001</spell>."
    )
