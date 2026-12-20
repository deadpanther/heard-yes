"""Final text-normalization layer: makes agent replies sound natural when spoken.

Formats follow Cartesia's TTS prompting tips (times as "2:30 PM", plain text, terminal
punctuation, <spell> for codes):
https://docs.cartesia.ai/build-with-cartesia/capability-guides/prompting-tips

Deterministic and idempotent (running it twice gives the same text). Applied to every reply
before it reaches the caller, so dates/times from tool results or the model are always spoken
the same way, and the weekday is computed from the date (never trusted from the model).

    "Fri, 10 Nov 2026 at 14:00"        -> "Tuesday, the 10th of November at 2 PM."
    "2026-11-10T09:30"                 -> "Tuesday, the 10th of November at 9:30 AM."
    "Dr. Sarah Chen, MD, FACC"         -> "Doctor Sarah Chen."

Two layers, because Cartesia's own normalizer runs only inside TTS and never returns text
(https://docs.cartesia.ai/build-with-cartesia/capability-guides/text-normalization):
- normalize_for_speech(): ours, local, always on. Its output is the chat text, so chat stays
  correct when TTS is off or Cartesia is down. It also covers Cartesia's documented gaps
  (date ranges, 24-hour times read as "fourteen thirty", uncommon titles).
- cartesia_transcript(): adds Cartesia-only markup (<spell>) for the TTS request. Send it with
  Cartesia's default normalization ("auto") so it can still handle currency, phone numbers and units.
"""

import re
from datetime import date

from app.core.clock import clinic_now

MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]
CREDENTIALS = ["FNP-BC", "FAAOS", "FACC", "FAAP", "FAAD", "MSN", "PhD", "DDS", "MD", "DO", "NP", "RN", "PA-C"]
# A bare "H:MM" (no AM/PM, no leading zero) with an hour below this is in the afternoon: the clinic
# is open about 8 AM to 6 PM, so "3:30" means 3:30 PM. Tools always write zero-padded 24-hour times.
AFTERNOON_BELOW_HOUR = 7

_MONTH = (r"(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
          r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_WEEKDAY = (r"(?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday"
            r"|mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)\.?,?\s+)?")
_DAY = r"(?:the\s+)?(?P<day>\d{1,2})(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s+(?P<year>\d{4}))?"

_ISO = re.compile(r"\b(?P<year>\d{4})-(?P<m>\d{2})-(?P<day>\d{2})(?:[T ](?P<time>\d{2}:\d{2})(?::\d{2})?)?\b")
_ISO_PREFIXED = re.compile(_WEEKDAY + _ISO.pattern, re.IGNORECASE)
_DAY_FIRST = re.compile(rf"\b{_WEEKDAY}{_DAY}(?:\s+of)?\s+{_MONTH}{_YEAR}\b", re.IGNORECASE)
_MONTH_FIRST = re.compile(rf"\b{_WEEKDAY}{_MONTH}\s+{_DAY}\b(?!:){_YEAR}", re.IGNORECASE)

_WEEKDAYS = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"
# "...of December-Saturday, the 12th..." after date conversion -> "...of December to Saturday..."
_DATE_RANGE = re.compile(rf"(of [A-Z][a-z]+(?: \d{{4}})?)\s*[-–—]\s*(?=(?:{_WEEKDAYS}), the )")
_TIME_RANGE = re.compile(r"\b(\d{1,2}:\d{2})\s*[-–—]\s*(\d{1,2}:\d{2})\b")
_CLOCK = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?!\d)(?:\s*([ap])\.?\s?m\b\.?)?", re.IGNORECASE)
_BARE_HOUR = re.compile(r"(?<![\d:])(1[0-2]|0?[1-9])\s*([ap])\.?\s?m\b\.?", re.IGNORECASE)

_DOCTOR = re.compile(r"\bDr\b\.?(?=\s+[A-Z])")
_CREDENTIALS = re.compile(
    r"(?:,\s*(?:" + "|".join(re.escape(c) for c in CREDENTIALS) + r"))+(?![\w-])"
)
_MARKDOWN = re.compile(r"\*+|__|`|^\s*#+\s*|^\s*(?:[-•]|\d+[.)])\s+", re.MULTILINE)
# Emoji and pictographs: TTS reads or garbles them.
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
# IDs like APT-00042, ESC-0001, DOC-001, PAT-1001: spelled character by character in speech.
_SPELL_ID = re.compile(r"\b([A-Z]{2,5})-(\d{2,8})\b")


def _ordinal(n: int) -> str:
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _spoken_date(d: date, today: date) -> str:
    year = f" {d.year}" if d.year != today.year else ""
    return f"{d:%A}, the {_ordinal(d.day)} of {d:%B}{year}"


def _resolve(year: str | None, month: int, day: int, today: date) -> date | None:
    """A date without a year is the nearest one: next year's, this year's or last year's (a tie
    goes forward). None for no such date (31 November): the text is left alone."""
    candidates = []
    for y in [int(year)] if year else [today.year + 1, today.year, today.year - 1]:
        try:
            candidates.append(date(y, month, day))
        except ValueError:
            pass  # e.g. 29 February in a common year
    return min(candidates, key=lambda d: abs(d - today), default=None)


def _month_number(match: re.Match) -> int | None:
    text = match.group("month")
    if text == "may":
        return None  # lowercase "may" is usually the verb
    return next(i for i, name in enumerate(MONTHS, 1) if name.startswith(text.lower().rstrip(".")[:3]))


def _replace_named(text: str, pattern: re.Pattern, today: date) -> str:
    def sub(m: re.Match) -> str:
        month = _month_number(m)
        resolved = month and _resolve(m.group("year"), month, int(m.group("day")), today)
        return _spoken_date(resolved, today) if resolved else m.group(0)
    return pattern.sub(sub, text)


def _replace_iso(text: str, today: date) -> str:
    def sub(m: re.Match) -> str:
        resolved = _resolve(m.group("year"), int(m.group("m")), int(m.group("day")), today)
        if not resolved:
            return m.group(0)
        time = f" at {m.group('time')}" if m.group("time") else ""
        return _spoken_date(resolved, today) + time
    return _ISO_PREFIXED.sub(sub, text)


def _spoken_time(hour: int, minute: int, meridiem: str | None, bare: bool = False) -> str:
    if meridiem:
        suffix = f"{meridiem.upper()}M"
    else:  # 24-hour clock, except a bare afternoon hour ("3:30")
        suffix = "PM" if hour >= 12 or (bare and 0 < hour < AFTERNOON_BELOW_HOUR) else "AM"
        hour = hour % 12 or 12
    return f"{hour}:{minute:02d} {suffix}" if minute else f"{hour} {suffix}"


def _replace_times(text: str) -> str:
    text = _TIME_RANGE.sub(r"\1 to \2", text)
    def clock(m: re.Match) -> str:
        bare = not m.group(1).startswith("0")
        return _spoken_time(int(m.group(1)), int(m.group(2)), m.group(3), bare) + _sentence_end(m)
    def bare(m: re.Match) -> str:
        return _spoken_time(int(m.group(1)), 0, m.group(2)) + _sentence_end(m)
    return _BARE_HOUR.sub(bare, _CLOCK.sub(clock, text))


def _sentence_end(m: re.Match) -> str:
    """The "." of "p.m." doubles as a full stop when the sentence ends there: keep it."""
    if not m.group(0).lower().endswith("m."):
        return ""
    rest = m.string[m.end():]
    return "." if not rest.strip() or re.match(r"\s+[A-Z]", rest) else ""


def _drop_repeated_sentences(text: str) -> str:
    """Small models occasionally repeat their whole reply; never say a sentence twice."""
    seen: set[str] = set()
    kept = []
    for sentence in re.split(r"(?<=[.?!])\s+", text):
        key = sentence.lower()
        if key not in seen:
            seen.add(key)
            kept.append(sentence)
    return " ".join(kept)


# Typographic quotes -> ASCII, so every downstream regex (e.g. the verifier's "you're booked")
# sees one form. TTS reads both the same.
_STRAIGHT_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def normalize_for_speech(text: str, today: date | None = None) -> str:
    today = today or clinic_now().date()
    text = _MARKDOWN.sub("", text).translate(_STRAIGHT_QUOTES)
    text = _replace_iso(text, today)
    text = _replace_named(text, _DAY_FIRST, today)
    text = _replace_named(text, _MONTH_FIRST, today)
    text = _DATE_RANGE.sub(r"\1 to ", text)
    text = _replace_times(text)
    text = _DOCTOR.sub("Doctor", text)
    text = _CREDENTIALS.sub("", text)
    text = _EMOJI.sub("", text).replace(" & ", " and ")
    text = _drop_repeated_sentences(re.sub(r"\s+", " ", text).strip())
    # Cartesia needs terminal punctuation to flush audio cleanly.
    return text if not text or text[-1] in ".?!" else f"{text}."


def cartesia_transcript(text: str) -> str:
    """TTS-only markup on normalized text: spell IDs like APT-00042 as <spell>APT 00042</spell>
    (space = short pause between letters and digits; no punctuation inside the tag)."""
    return _SPELL_ID.sub(r"<spell>\1 \2</spell>", text)
