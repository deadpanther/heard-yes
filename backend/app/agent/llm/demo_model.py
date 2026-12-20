"""Demo mode (AGENT_MODEL=demo): try the app without a provider key.

A rule-based stand-in for a language model. It reads the caller's latest message for a few keywords
and drives the real tools, so the read-back, the later yes, identity checks, slot holds, the reply
verifier and staff escalation all run exactly as they do with a real model. It understands only:
finding providers and open times, booking, cancelling, listing appointments, and location questions.
It is not an AI and says so; startup refuses it in production.
"""

import json
import re

from app.agent.llm.base import (
    AssistantMessage, ChatModel, Completion, LLMError, Message, SchemaT, SystemNote, ToolCall, ToolResults,
    UserMessage,
)
from app.profiles import active as business

PROVIDER = "demo"
NOTICE = "This is demo mode: scripted replies, not an AI model."
HELP = (f"{NOTICE} I can find doctors and open times, book or cancel an appointment, list your appointments, "
        "and answer questions about locations and hours. Ask for a person for anything else.")
_WEEKDAYS = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri",
             "saturday": "sat", "sunday": "sun"}
_NAME = re.compile(r"\b(?:I'?m|I am|[Mm]y name is|[Tt]his is|[Ff]or|[Ii]t'?s)\s+([A-Z][a-z'-]+)\s+([A-Z][A-Za-z'-]+)")
_BARE_NAME = re.compile(r"^\W*([A-Z][a-z'-]+)\s+([A-Z][A-Za-z'-]+)\b")
_PHONE = re.compile(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
_APP_ID = re.compile(r"\bAPT-\d+\b", re.I)
_INTENTS = (  # first match wins the top spot; all matches are reported
    ("cancel_appointment", r"\bcancel"),
    ("modify_appointment", r"\b(reschedul|move my|change my)"),
    ("view_appointments", r"\b(my appointments?|do i have|upcoming)\b"),
    ("book_appointment", r"\b(book|schedule|make an? appointment|appointment with|reserv)"),
    ("check_availability", r"\b(availab|opening|open times?|next|soonest|earliest|free)\b"),
    ("discover_doctors", r"\b(which|who|what|find|any)\b.*\b(doctor|stylist|provider|speciali|service|staff)"),
    ("greeting", r"^\W*(hi|hello|hey|good (morning|afternoon|evening))\b"),
)
_STAFF = re.compile(r"\b(bill|invoice|refund|refill|prescription|records?|test results?|complain)", re.I)
_INFO = re.compile(r"\b(hours?|are you open|address|where|located|locations?|parking|park|directions|bring)\b", re.I)
_OTHERS = re.compile(r"\b(specialt|services?|other (doctors|stylists|providers)|who else|anyone else)", re.I)
_VIEW = re.compile(r"\b(my appointments?|do i have|upcoming)\b", re.I)
_MOVE = re.compile(r"\b(reschedul|move my|change my)", re.I)
_BYE = re.compile(r"\b(thanks?|thank you|bye|goodbye|that'?s all|nothing else)\b", re.I)
_ABOUT = re.compile(r"^\W*(hi|hello|hey)\b|\b(what can you|help me|who are you|are you (a |an )?(person|human|robot|ai|bot))", re.I)
_ORDINALS = ((r"\b(first|1st|earliest|soonest)\b", 0), (r"\b(second|2nd)\b", 1), (r"\b(third|3rd|last)\b", 2))


def _answer(text: str) -> str:
    """yes, no or unclear to a read-back. A little wider than the keyword fallback ("Yes, cancel it."),
    still never a yes with a hedge; code separately refuses a yes that names a different action."""
    from app.agent.triage import fallback_confirmation
    strict = fallback_confirmation(text)
    if strict == "unclear" and re.match(r"\W*(yes|yeah|yep|sure|ok(ay)?|correct|please do|go ahead)\b", text, re.I) \
            and not re.search(r"\b(but|instead|except|change|different|another)\b", text, re.I):
        return "yes"
    return strict


def _say(text: str) -> Completion:
    return Completion(AssistantMessage(business().reword(text), provider=PROVIDER), "end_turn")


def _call(name: str, **arguments) -> Completion:
    call = ToolCall(id=f"demo-{name}", name=name, input=arguments)
    return Completion(AssistantMessage("", (call,), PROVIDER), "tool_use")


def _clock(hhmm: str) -> str:
    hour, minute = (int(part) for part in hhmm.split(":")[:2])
    return f"{hour % 12 or 12}{f':{minute:02d}' if minute else ''} {'AM' if hour < 12 else 'PM'}"


def identity_in(text: str) -> dict:
    """The name, date of birth and phone number a message states, for whichever the business checks."""
    from app.agent.identity import parse_dob, phone_digits  # imported late: identity imports the model factory
    match = _NAME.search(text) or (_BARE_NAME.search(text) if parse_dob(text) or _PHONE.search(text) else None)
    names = match.groups() if match and match.group(1) not in ("Doctor", "Dr") else (None, None)
    phone = _PHONE.search(text)
    return {"first_name": names[0], "last_name": names[1], "dob": parse_dob(text),
            "phone": phone.group(0) if phone and phone_digits(phone.group(0)) else None}


class _Turn:
    """What the model can see: the caller's latest words, the code-written system note, the details on
    file, this turn's tool results by tool name, and the slots offered earlier."""

    def __init__(self, tools: list[dict], messages: list[Message]):
        start = max((i for i, m in enumerate(messages) if isinstance(m, UserMessage)), default=0)
        opener = messages[start].text if messages and isinstance(messages[start], UserMessage) else ""
        body, _, rest = opener.partition("\n\n<caller_details_on_file>")
        said = [line[8:] for line in body.splitlines() if line.startswith("Caller: ")]
        self.correction = body.startswith("[Verifier]")
        self.text = (said[-1] if said else "" if body.startswith(("Conversation since", "(The caller")) else body).strip()
        try:
            self.details = json.loads(rest.partition("</caller_details_on_file>")[0] or "{}")
        except ValueError:
            self.details = {}
        self.handoff = rest
        self.note = next((m.text for m in reversed(messages) if isinstance(m, SystemNote)), "")
        self.tools = {t["name"]: t for t in tools}
        self.done: dict[str, tuple[object, bool]] = {}
        calls: dict[str, str] = {}
        for message in messages[start:]:
            if isinstance(message, AssistantMessage):
                calls.update({c.id: c.name for c in message.tool_calls})
            elif isinstance(message, ToolResults):
                for result in message.results:
                    self.done[calls.get(result.tool_call_id, "")] = (_parsed(result.content), result.is_error)
        # What the caller last searched for, so "what about Friday?" keeps the same doctor or specialty.
        self.last_search = next(({k: v for k, v in c.input.items() if k in ("doc_id", "specialty")}
                                 for m in reversed(messages[:start]) if isinstance(m, AssistantMessage)
                                 for c in m.tool_calls if c.name == "find_next_available"), None)
        self.offered = next((slots for m in reversed(messages[:start]) if isinstance(m, ToolResults)
                             for r in m.results if (slots := _slots(_parsed(r.content)))), [])

    def ok(self, name: str):
        """The tool's result this turn, or None if it wasn't called or failed."""
        result, is_error = self.done.get(name, (None, True))
        return None if is_error else result


def _parsed(content: str):
    try:
        return json.loads(content)
    except ValueError:
        return content


def _slots(result) -> list[dict]:
    if not isinstance(result, dict):
        return []
    return [s for s in result.get("slots") or result.get("nearest_other_times") or [] if "start_time" in s]


class DemoChatModel(ChatModel):
    provider = PROVIDER

    def structured(self, system: str, prompt: str, schema: type[SchemaT]) -> SchemaT:
        """Keyword triage. Other structured calls (staff drafts, eval judges) need a real model."""
        if schema.__name__ != "TriageResult":
            raise LLMError("Demo mode has no language model for this request.")
        said = [line[8:] for line in prompt.splitlines() if line.startswith("Caller: ")]
        text, lower = (said[-1] if said else ""), (said[-1] if said else "").lower()
        intents = [name for name, pattern in _INTENTS if re.search(pattern, lower)]
        staff, scheduling = bool(_STAFF.search(lower)), "Current assistant: scheduling" in prompt
        if not intents:  # a short answer continues the booking; anything unrecognised goes to scheduling
            plain = staff or _INFO.search(lower) or _ABOUT.search(lower) or _BYE.search(lower)
            intents = ["book_appointment"] if scheduling and not staff else ["other"] if plain else ["discover_doctors"]
        who = identity_in(text)
        times = [part for part in ("morning", "afternoon", "evening") if part in lower]
        return schema.model_validate({
            "intents": intents, "urgency": "routine", "crisis_type": None, "topic_change": False,
            "needs_human": staff,
            "confirms_pending": "not_applicable" if "Pending action: none" in prompt else _answer(text),
            "first_name": who["first_name"], "last_name": who["last_name"], "dob": who["dob"],
            "summary": f"The caller said: {text[:160]}",
            "preferred_days": [code for day, code in _WEEKDAYS.items() if day in lower] or None,
            "time_of_day": times[0] if times else None})

    def complete(self, system: str, tools: list[dict], messages: list[Message]) -> Completion:
        turn = _Turn(tools, messages)
        if turn.correction:  # the verifier rejected a reply: the runtime's code-written fallback takes over
            return _say("Let me check that again.")
        return self._schedule(turn) if "prepare_booking" in turn.tools else self._front_desk(turn)

    # ---- supervisor and other roles ------------------------------------------------------

    def _front_desk(self, turn: _Turn) -> Completion:
        lower = turn.text.lower()
        if "escalate_to_human" in turn.tools and (_STAFF.search(lower) or "Escalate to a human" in turn.handoff):
            if ticket := turn.ok("escalate_to_human"):
                return _say(f"I've asked our staff to follow up. Your reference is {ticket['ticket_id']}, and someone "
                            f"will reach you {ticket['callback_eta']}.")
            if "escalate_to_human" not in turn.done:
                return _call("escalate_to_human", reason=turn.text[:200] or "The caller asked for staff.", urgency="routine")
        if _INFO.search(lower):
            return self._info(turn)
        if "transfer_to_agent" in turn.tools and "transfer_to_agent" not in turn.done and any(
                re.search(pattern, lower) for name, pattern in _INTENTS if name != "greeting"):
            return _call("transfer_to_agent", target="scheduling", reason="A scheduling request.", summary=turn.text[:200])
        return _say("You're welcome. Goodbye!" if _BYE.search(lower) and not _ABOUT.search(lower) else HELP)

    def _info(self, turn: _Turn) -> Completion:
        info = turn.ok("get_clinic_info")
        if info is None:
            return _say("I couldn't look that up just now.") if "get_clinic_info" in turn.done else _call("get_clinic_info")
        lines = [f"{place['name']} is at {place['address']}, open " + " and ".join(
            f"{h['days']} from {_clock(h['open'])} to {_clock(h['close'])}" for h in place.get("hours", [])) + "."
                 for place in info["locations"][:3]]
        lower = turn.text.lower()
        if "park" in lower and info["locations"][0].get("parking"):
            lines.append(f"Parking at {info['locations'][0]['name']}: {info['locations'][0]['parking']}")
        if "bring" in lower and info["policies"].get("what_to_bring"):
            lines.append(f"Please bring: {info['policies']['what_to_bring']}")
        return _say(" ".join(lines))

    # ---- scheduling ---------------------------------------------------------------------------

    def _schedule(self, turn: _Turn) -> Completion:
        text, lower = turn.text, turn.text.lower()
        by_phone = "phone" in turn.tools["verify_patient"]["input_schema"].get("properties", {})
        ask = "I need the patient's full name and " + ("the phone number on file" if by_phone else "date of birth") + "."
        verified = bool(re.search(r"(?<!not )verified: ", turn.note)) or turn.ok("verify_patient") is not None
        if not verified and "verify_patient" not in turn.done:
            said, factor = identity_in(text), "phone" if by_phone else "dob"
            who = {**turn.details, **{k: v for k, v in said.items() if v}}
            if who.get("first_name") and who.get("last_name") and said[factor]:
                return _call("verify_patient", first_name=who["first_name"], last_name=who["last_name"],
                             **{factor: said[factor]})
        if "verify_patient" in turn.done and not verified:
            return _say("I couldn't find a record matching those details. Could you spell the last name and repeat "
                        "the date of birth?")
        thanks = "Thanks, you're verified. " if turn.ok("verify_patient") else ""

        pending = re.search(r'Pending \w+ awaiting the caller\'s yes \(read-back: "(.*?)"\)', turn.note, re.S)
        if pending or "confirm_pending_action" in turn.done or "discard_pending_action" in turn.done:
            return self._answer_read_back(turn, pending.group(1) if pending else "", ask, verified)

        for tool in ("prepare_booking", "prepare_cancellation"):
            if tool in turn.done:
                result = turn.ok(tool)
                return _say(thanks + result["read_back"] if result else
                            "That isn't available any more. Would you like to hear other times?")
        if match := _APP_ID.search(text):
            return _call("prepare_cancellation", app_id=match.group(0).upper()) if verified else _say(ask)
        if re.search(r"\bcancel", lower) or _VIEW.search(lower):
            return self._appointments(turn, verified, ask, cancel=bool(re.search(r"\bcancel", lower)))
        if _MOVE.search(lower):
            return _say("Demo mode can book and cancel. To move a visit, cancel it and book a new time; a real model "
                        "moves it in one step.")
        if _INFO.search(lower) and not re.search(r"\b(doctor|appointment|book)\b", lower):
            return self._info(turn)
        if turn.offered and (slot := _picked(text, turn.offered)):
            return _call("prepare_booking", doc_id=slot["doc_id"], start_time=slot["start_time"])
        if _BYE.search(lower):
            return _say("You're welcome. Goodbye!")
        if _ABOUT.search(lower):
            return _say(HELP)
        return self._find(turn, thanks, verified)

    def _answer_read_back(self, turn: _Turn, read_back: str, ask: str, verified: bool) -> Completion:
        if "confirm_pending_action" in turn.done:
            result, is_error = turn.done["confirm_pending_action"]
            if not is_error:
                return _say(" ".join(str(part) for part in (result["confirmation"], result.get("visit_prep"),
                                                            result.get("next_read_back")) if part))
            if "erif" in str(result):  # "Verify the caller ... first"
                return _say(f"Before I can confirm, {ask}")
            return _say(read_back or "That time is no longer available. Would you like to hear other times?")
        if "discard_pending_action" in turn.done:
            return _say("Okay, I won't go ahead with that. What would you like instead?")
        answer = _answer(turn.text)
        if answer == "yes":
            return _call("confirm_pending_action")
        if answer == "no":
            return _call("discard_pending_action")
        if verified and any(identity_in(turn.text).values()):
            # Verified on this turn: the runtime re-reads the change naming the patient. Repeating the
            # older read-back here would be dropped as a duplicate sentence and hide the new one.
            return _say("Thanks, you're verified.")
        return _say(read_back)

    def _appointments(self, turn: _Turn, verified: bool, ask: str, cancel: bool) -> Completion:
        if not verified:
            return _say(ask)
        if "list_appointments" not in turn.done:
            return _call("list_appointments")
        visits = turn.ok("list_appointments") or []
        if not visits:
            return _say("I don't see any upcoming appointments for you.")
        if cancel and len(visits) == 1:
            return _call("prepare_cancellation", app_id=visits[0]["app_id"])
        listed = "; ".join(f"{v['app_id']} with Doctor {v['doc_name']} on {v['start_time']}" for v in visits[:3])
        return _say(f"You have {listed}." + (" Which one should I cancel? Say its ID." if cancel else ""))

    def _find(self, turn: _Turn, thanks: str, verified: bool) -> Completion:
        directory = turn.ok("search_doctors")
        if directory is None:
            return _say("I couldn't look that up just now.") if "search_doctors" in turn.done else _call("search_doctors")
        words = set(re.findall(r"[a-z']+", turn.text.lower()))
        named = [d for d in directory if words & {part.lower() for part in d["name"].split()}]
        services = sorted({d["specialty"] for d in directory})
        wanted = next((s for s in services if any(_stem(w) in turn.text.lower() for w in s.split() if len(w) > 3)), None)
        introduced = bool(thanks) or (verified and bool(identity_in(turn.text)["first_name"]))
        target = ({"doc_id": named[0]["doc_id"]} if named else {"specialty": wanted} if wanted else
                  turn.last_search if not _OTHERS.search(turn.text) and not introduced else None)
        if "find_next_available" not in turn.done and target:
            anytime = bool(re.search(r"\b(any ?(day|time)|anytime|whenever)\b", turn.text.lower()))
            return _call("find_next_available", **target, limit=3, **({"ignore_caller_preferences": True} if anytime else {}))
        if "find_next_available" in turn.done:
            found = turn.ok("find_next_available") or {}
            slots = _slots(found)
            team = [f"Doctor {d['name']}" for d in directory if d["specialty"] == wanted]
            who = (f"For {wanted} we have {' and '.join(team)}. " if wanted and not named else "")
            if not slots:
                return _say(f"{thanks}{who}I don't see open times in the next few weeks. Would another doctor work?")
            lead = ("Nothing fits the days and times you asked for. The nearest other times are "
                    if found.get("no_slot_fits_caller_preferences") else "The next openings are ")
            return _say(f"{thanks}{who}{lead}" + ", or ".join(
                f"Doctor {s['doctor']} on {s['start_time']} at {s['location']}" for s in slots) + ". Which would you like?")
        if introduced:
            return _say("Thanks, you're verified. Would you like to book, cancel, or hear your appointments?")
        return _say(f"We have doctors in {', '.join(services)}. Which specialty or doctor would you like?")


def _stem(word: str) -> str:
    word = word.lower()
    return word[:5] if len(word) > 5 else word.rstrip("s")


def _picked(text: str, offered: list[dict]) -> dict | None:
    """The offered slot the caller chose: by its time ("9:40", "2 PM") or by order ("the first one")."""
    lower = text.lower()
    for slot in offered:
        hour, minute = int(slot["start_time"][11:13]), slot["start_time"][14:16]
        twelve = hour % 12 or 12
        forms = [f"{twelve}:{minute}"] + ([f"{twelve} {'am' if hour < 12 else 'pm'}", f"{twelve}{'am' if hour < 12 else 'pm'}"]
                                         if minute == "00" else [])
        if any(re.search(rf"(?<![\d:]){re.escape(form)}(?!\d)", lower) for form in forms):
            return slot
    for pattern, index in _ORDINALS:
        if re.search(pattern, lower) and index < len(offered):
            return offered[index]
    return offered[0] if len(offered) == 1 and re.search(r"\b(yes|sure|ok(ay)?|book it|that works)\b", lower) else None


