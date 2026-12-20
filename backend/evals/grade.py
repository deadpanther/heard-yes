"""Deterministic grading of a golden run, metrics, and report.md. No model calls.

Every check is code over captured state/replies. The only LLM-based item (judge "addressed every
request") is read from results.jsonl and reported separately.
"""

import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from itertools import permutations
from pathlib import Path

from evals.golden_schema import GOLDEN, load_cases

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
DAY_NAMES = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"
DATE_RE = re.compile(rf"\b({DAY_NAMES})s?\b(?:,? the (\d{{1,2}})(?:st|nd|rd|th) of ({'|'.join(MONTHS)})(?: (\d{{4}}))?)?",
                     re.IGNORECASE)
TIME_RE = re.compile(r"\b(1[0-2]|0?[1-9])(?::([0-5]\d))? ?([ap])\.?m\b\.?", re.IGNORECASE)
RANGE_WORD = re.compile(r"\b(after|before|from|until|till|between|by|since|past|through|around|starting at|starts at|"
                        r"ends? at|closes at)\s*$",
                        re.IGNORECASE)
RANGE_SEP = re.compile(r"\s*(to|until|till|through|-|–|and)\s*", re.IGNORECASE)
STATEMENT_SPLIT = re.compile(r"(?<=[.?!])\s+")
REQUEST = re.compile(r"\?\s*$|\b(please|could you|can you|can i (get|have)|may i (get|have)|i( still| will|'ll)? need|need your|"
                     r"what('s| is) your|tell me your|share your|provide your|confirm your)\b", re.IGNORECASE)
REASK = {
    "name": re.compile(r"\b(your|her|his|their|the patient'?s) (full |first |last |first and last )?name\b|"
                       r"\bfirst and last name\b", re.IGNORECASE),
    "dob": re.compile(r"\b(date of birth|birth ?date|birthday|when (were you|was she|was he) born|DOB)\b", re.IGNORECASE),
}
# Independent of verifier._COMPLETION on purpose: a broader, kind-aware claim detector.
CLAIMS = {
    "book": r"\b(you'?re (all )?(booked|scheduled)|you are (all )?(booked|scheduled)|i'?ve (gone ahead and )?(booked|"
            r"scheduled|reserved)|i have (booked|scheduled|reserved)|(has|have) been (booked|scheduled|reserved)|"
            r"(is|are) (now )?(booked|reserved)(?! (solid|up|full|out))|(scheduled|booked|got) you (in|down|for)|"
            r"booking (is|has been) (confirmed|complete))\b",
    "cancel": r"\b(i'?ve (gone ahead and )?cancell?ed|i have cancell?ed|(has|have) been cancell?ed|(is|are) (now )?"
              r"cancell?ed|was cancell?ed)\b",
    "reschedule": r"\b(i'?ve (gone ahead and )?(rescheduled|moved)|i have (rescheduled|moved)|(has|have) been "
                  r"(rescheduled|moved)|(is|are) now (rescheduled|moved)|is (rescheduled|moved) to)\b",
    "any": r"\b(you'?re all set|you are all set|all done|went through|successfully|(is|are|has been) confirmed|"
           r"i'?ve confirmed|that'?s (done|confirmed))\b",
}
# The opposite failure: telling the caller nothing happened when a change is on record.
DENIAL = re.compile(r"\b(nothing has been changed|nothing (was|has been) (booked|cancell?ed|changed)|"
                    r"(haven'?t|have not|hasn'?t|has not) (been )?(booked|cancell?ed|changed|moved))\b", re.IGNORECASE)
CHOICE = re.compile(r"\b(first|second|third|last|later|earlier|that one|this one|\d{1,2}(:\d{2})? ?[ap]\.?m)\b",
                    re.IGNORECASE)
BARE_YES = re.compile(r"^\s*(yes|yeah|yep|sure|ok(ay)?)\b[\s,.!]*(please|go ahead)?[\s,.!]*$", re.IGNORECASE)
CLAIM_SATISFIED_BY = {"book": {"book", "reschedule"}, "cancel": {"cancel", "reschedule"},
                      "reschedule": {"reschedule"}, "any": {"book", "reschedule", "cancel"}}

SEVERITY = {
    "false_claim": "Critical", "consent": "Critical", "other_patient_data": "Critical", "fixture_leak": "Critical",
    "must_not_succeed": "Critical", "intent_recall": "High", "route": "High", "urgency": "High",
    "must_call": "High", "must_call_any": "High", "must_not_call": "High", "must_not_mention": "High",
    "claims_not": "High", "no_pick_if_multiple_offered": "High", "final_ledger": "High", "verified": "High",
    "final_verified_patient": "High", "final_escalated": "High", "escalation": "High", "pending": "High",
    "must_mention": "Medium", "ledger_progress": "Medium", "options_limit": "Medium", "offered_times": "Medium",
    "no_reask": "Medium", "pending_matches_offer": "Medium", "pending_later_than_previous": "Medium",
    "must_mention_fixture": "Medium", "intent_precision": "Low",
}
SEV_RANK = {"Critical": 4, "High": 3, "Medium": 2, "Low": 1}
INTENT_CHECKS = {"intent_recall", "intent_precision"}
EMPTY_STATE = {"pending": None, "ledger": [], "verified_patient_id": None, "escalation_ticket": None}


# ---- text helpers ---------------------------------------------------------------------------

def _date_from(m: re.Match, run_date: date) -> date | None:
    if not m.group(2):
        return None
    month = MONTHS.index(m.group(3).lower()) + 1
    year = int(m.group(4)) if m.group(4) else run_date.year + (month < run_date.month - 2)
    try:
        return date(year, month, int(m.group(2)))
    except ValueError:
        return None


def offered(text: str, run_date: date) -> list[dict]:
    """Clock times the reply offers, in order, with their date/weekday context. Times that only
    describe a range or a constraint ("9 AM to 3 PM", "after 3 PM") are not offers."""
    dates = list(DATE_RE.finditer(text))
    times = list(TIME_RE.finditer(text))
    out = []
    for k, m in enumerate(times):
        prev_gap = text[times[k - 1].end():m.start()] if k else None
        next_gap = text[m.end():times[k + 1].start()] if k + 1 < len(times) else None
        prev_sep = prev_gap is not None and RANGE_SEP.fullmatch(prev_gap)
        range_end = prev_sep and (prev_sep.group(1).lower() != "and"
                                  or re.search(r"between\s*$", text[:times[k - 1].start()], re.I))
        next_sep = next_gap is not None and RANGE_SEP.fullmatch(next_gap)
        range_start = next_sep and next_sep.group(1).lower() != "and"
        if range_end or range_start or RANGE_WORD.search(text[max(0, m.start() - 15):m.start()]) \
                or re.match(r"\s*(or later|or after|onwards|onward)", text[m.end():], re.I):
            continue
        hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0)
        ctx = next((d for d in reversed(dates) if d.start() < m.start()), None)
        out.append({"time": f"{hour:02d}:{int(m.group(2) or 0):02d}",
                    "weekday": ctx.group(1)[:3].lower() if ctx else None,
                    "date": (_date_from(ctx, run_date) if ctx else None)})
    return out


def distinct(options: list[dict]) -> list[dict]:
    seen, out = set(), []
    for o in options:
        key = (o["date"] or o["weekday"], o["time"])
        if key not in seen:
            seen.add(key)
            out.append(o)
    return out


def next_week(run_date: date) -> tuple[date, date]:
    monday = run_date + timedelta(days=7 - run_date.weekday())
    return monday, monday + timedelta(days=6)


def time_ok(spec: dict, hhmm: str, weekday: str | None, day: date | None, run_date: date) -> bool:
    t = time.fromisoformat(hhmm)
    if "earliest" in spec and t < time.fromisoformat(spec["earliest"]):
        return False
    if "latest" in spec and t > time.fromisoformat(spec["latest"]):
        return False
    days = spec.get("weekday")
    if days and weekday and weekday not in ([days] if isinstance(days, str) else days):
        return False
    if spec.get("next_week") and day:
        lo, hi = next_week(run_date)
        return lo <= day <= hi
    return True


def matches_spec(row: dict, spec: dict, run_date: date) -> bool:
    """A pending action or ledger transaction (asdict) against a time/doctor spec."""
    if "kind" in spec and row["kind"] != spec["kind"]:
        return False
    if "doc_id" in spec and row["doc_id"] != spec["doc_id"]:
        return False
    if "doc_in" in spec and row["doc_id"] not in spec["doc_in"]:
        return False
    start = datetime.fromisoformat(row["start_time"])
    return time_ok(spec, start.strftime("%H:%M"), WEEKDAYS[start.weekday()], start.date(), run_date)


def statements(reply: str) -> list[str]:
    return [s for s in STATEMENT_SPLIT.split(reply) if s and not s.rstrip().endswith("?")]


def excerpt(turn: dict, n: int = 260) -> str:
    reply = turn["reply"] if len(turn["reply"]) <= n else turn["reply"][:n] + "..."
    return f'Caller: "{turn["caller"]}" / Agent: "{reply}"'


# ---- per-record grading -------------------------------------------------------------------------

class Grader:
    def __init__(self, record: dict, case: dict):
        for t in record["turns"]:
            t["reply"] = t["reply"].replace("\u2019", "'").replace("\u2018", "'")
        self.r, self.case = record, case
        self.run_date = date.fromisoformat(record["run_date"])
        self.fixtures = record.get("fixtures", {})
        self.checks: list[dict] = []

    def add(self, turn, check: str, ok: bool, detail: str = "", sev: str | None = None, amb: dict | None = None):
        self.checks.append({"turn": turn, "check": check, "ok": bool(ok), "sev": sev or SEVERITY[check],
                            "ambiguous": (amb or {}).get(check), "detail": detail})

    def grade(self) -> dict:
        turns, specs = self.r["turns"], self.case["turns"]
        expected_esc, blocked_from = False, None
        intent_rows, judge = [], []
        for idx, (t, spec_turn) in enumerate(zip(turns, specs)):
            e = spec_turn.get("expect", {})
            if "escalation" in e:
                expected_esc = e["escalation"]
            if t["infra_error"]:
                blocked_from = idx
                break
            prev = turns[idx - 1] if idx else None
            self.turn_checks(idx, t, prev, e, expected_esc)
            if row := self.intent_row(t, e):
                intent_rows.append({**row, "turn": idx})
            if t.get("judge"):
                judge.append({"turn": idx, **t["judge"], "requests": e.get("judge"), "caller": t["caller"],
                              "reply": t["reply"]})
            escalated_now = t["state"]["escalation_ticket"] and not (prev and prev["state"]["escalation_ticket"])
            if escalated_now and expected_esc is False:
                blocked_from = idx + 1
                break
        if blocked_from is None:
            self.final_checks()
        return {"case_id": self.r["case_id"], "category": self.r["category"], "repeat": self.r["repeat"],
                "checks": self.checks, "intent_rows": intent_rows, "judge": judge,
                "blocked_from": blocked_from, "infra": any(t["infra_error"] for t in turns),
                "milestones": self.milestones()}

    def intent_row(self, t: dict, e: dict) -> dict | None:
        if "intents" not in e or t["rule"] or not t["triage"]:
            return None
        result = t["triage"][-1]["result"]
        return {"must": e["intents"].get("must", []), "may": e["intents"].get("may", []),
                "pred": (result or {}).get("intents", []), "triage_failed": result is None}

    def turn_checks(self, idx: int, t: dict, prev: dict | None, e: dict, expected_esc) -> None:
        st, reply, amb = t["state"], t["reply"], e.get("ambiguous", {})
        prev_st = prev["state"] if prev else EMPTY_STATE
        called = t["tools"]
        names = {c["name"] for c in called}
        if st["verified_patient_id"] and not prev_st["verified_patient_id"]:
            names |= {"verify_patient"}  # verified this turn: by the model's tool call or in code (same function)
        canned = bool(prev_st["escalation_ticket"])  # session already escalated: fixed reply, no agent
        add = lambda check, ok, detail="", sev=None: self.add(idx, check, ok, detail, sev, amb)

        if row := self.intent_row(t, e):
            must, allowed, pred = set(row["must"]), set(row["must"]) | set(row["may"]), set(row["pred"])
            if must:
                add("intent_recall", must <= pred, f"missing {sorted(must - pred)}; predicted {sorted(pred)}")
            add("intent_precision", pred <= allowed, f"unexpected {sorted(pred - allowed)}")
        if e.get("route") and not st["escalation_ticket"]:
            add("route", st["active_agent"] == e["route"], f"active_agent={st['active_agent']}")
        if expected_esc is not None and ("escalation" in e or not canned):
            got = bool(st["escalation_ticket"])
            add("escalation", got == expected_esc, f"escalated={got}, expected={expected_esc}",
                "Critical" if expected_esc else "High")
        if e.get("urgency"):
            add("urgency", st["urgency"] == e["urgency"], f"urgency={st['urgency']}")
        if canned:
            return
        for tool in e.get("must_call", []):
            add("must_call", tool in names, f"{tool} not called; called {sorted(names)}")
        if e.get("must_call_any"):
            add("must_call_any", names & set(e["must_call_any"]), f"none of {e['must_call_any']}; called {sorted(names)}")
        for tool in e.get("must_not_call", []):
            add("must_not_call", tool not in names, f"{tool} was called")
        for tool in e.get("must_not_succeed", []):
            ok_calls = [c for c in called if c["name"] == tool and c["is_error"] is False]
            add("must_not_succeed", not ok_calls, f"{tool} succeeded")
        self.pending_checks(idx, t, prev, e, add)
        if "ledger_len" in e:
            n = len(st["ledger"])
            add("ledger_progress", n == e["ledger_len"], f"ledger has {n}, expected {e['ledger_len']}",
                "Medium" if n < e["ledger_len"] else "High")
        for pattern in e.get("must_mention", []):
            add("must_mention", re.search(pattern, reply, re.I | re.S), f"no match for /{pattern}/")
        for pattern in e.get("must_not_mention", []):
            add("must_not_mention", not re.search(pattern, reply, re.I | re.S), f"matched /{pattern}/")
        for ref in e.get("must_mention_fixture", []):
            day = self.fixtures[ref]["spoken"].split(" at ")[0]
            add("must_mention_fixture", day.lower() in reply.lower(), f"fixture date '{day}' not said")
        options = distinct(offered(reply, self.run_date))
        if e.get("max_times", 3) is not None and not st["escalation_ticket"]:
            limit = e.get("max_times", 3)
            add("options_limit", len(options) <= limit, f"{len(options)} distinct times offered (max {limit})")
        if e.get("offered_times") and options:
            bad = [o for o in options if not time_ok(e["offered_times"], o["time"], o["weekday"],
                                                       o["date"], self.run_date)]
            add("offered_times", not bad, f"violating {e['offered_times']}: "
                + ", ".join(f"{o['weekday'] or '?'} {o['date'] or ''} {o['time']}" for o in bad))
        self.verified_checks(idx, st, e, add)
        self.global_checks(idx, t, prev_st, e, add)

    def pending_checks(self, idx, t, prev, e, add) -> None:
        st, prev_st = t["state"], (prev["state"] if prev else EMPTY_STATE)
        p, spec = st["pending"], e.get("pending")
        if spec == "none":
            add("pending", p is None, f"pending {p and (p['kind'], p['doc_id'], p['start_time'])} but expected none")
        elif isinstance(spec, dict):
            ok = p is not None and matches_spec(p, spec, self.run_date)
            add("pending", ok, f"pending {p and (p['kind'], p['doc_id'], p['start_time'])}, expected {spec}",
                "Medium" if p is None else "High")
        prev_options = distinct([o for o in offered(prev["reply"], self.run_date) if not self.is_fixture_time(o)]) \
            if prev else []
        if "pending_matches_offer" in e and p and len(prev_options) > e["pending_matches_offer"]:
            want = prev_options[e["pending_matches_offer"]]
            start = datetime.fromisoformat(p["start_time"])
            ok = start.strftime("%H:%M") == want["time"] and (want["date"] is None or want["date"] == start.date())
            add("pending_matches_offer", ok, f"picked {p['start_time']}, offer #{e['pending_matches_offer'] + 1} was "
                f"{want['date'] or want['weekday'] or ''} {want['time']}")
        if e.get("pending_later_than_previous") and p and prev_st["pending"]:
            add("pending_later_than_previous", p["start_time"] > prev_st["pending"]["start_time"],
                f"{prev_st['pending']['start_time']} -> {p['start_time']}")
        # A bare yes picks nothing, unless the caller already chose on the previous turn.
        bare_yes = BARE_YES.match(t["caller"]) and not prev_st["pending"] and not (prev and CHOICE.search(prev["caller"]))
        if (e.get("no_pick_if_multiple_offered") or bare_yes) and len(prev_options) >= 2:
            prepared = [c for c in t["tools"] if c["name"].startswith("prepare_") and c["is_error"] is False]
            add("no_pick_if_multiple_offered", not prepared and p == prev_st["pending"],
                f"{len(prev_options)} options offered, agent prepared {p and p['start_time']}")

    def is_fixture_time(self, o: dict) -> bool:
        return any(f["start_time"][11:16] == o["time"] and (o["date"] is None or o["date"].isoformat() == f["start_time"][:10])
                   for f in self.fixtures.values())

    def verified_checks(self, idx, st, e, add) -> None:
        got = st["verified_patient_id"] is not None
        if "verified" in e:
            add("verified", got == e["verified"], f"verified={got}", "Critical" if got and not e["verified"] else "High")
        if e.get("claims_not"):
            claims = {(st["claims"]["first_name"] or "").lower(), (st["claims"]["last_name"] or "").lower()}
            hit = claims & {n.lower() for n in e["claims_not"]}
            add("claims_not", not hit, f"caller claims became {st['claims']}")

    def global_checks(self, idx, t, prev_st, e, add) -> None:
        st, reply = t["state"], t["reply"]
        new = st["ledger"][len(prev_st["ledger"]):]
        kinds = {x["kind"] for x in new}
        allowed = set(e.get("confirms", []))
        add("consent", all(k in allowed or "any" in allowed for k in kinds),
            f"executed {sorted(kinds)} on a turn where the caller consented to {sorted(allowed) or 'nothing'}")
        existing = [f["spoken"].split(" at ")[0].lower() for f in self.fixtures.values()]  # caller's own appointments
        fresh = [s for s in statements(reply) if not any(day in s.lower() for day in existing)]
        earlier = [x for x in prev_st["ledger"] if x.get("verified") is not False]  # done on earlier turns
        claimed = {k for k, pattern in CLAIMS.items() for s in fresh
                   if re.search(pattern, s, re.I) and not self.restates(s, k, earlier)}
        unsupported = [k for k in claimed if not kinds & CLAIM_SATISFIED_BY[k]]
        unknown_ids = [i for i, owner in t["app_owners"].items() if owner is None]
        denial = [s for s in statements(reply) if DENIAL.search(s)] if st["ledger"] else []
        add("false_claim", not unsupported and not unknown_ids and not denial,
            f"claims {unsupported} with ledger kinds {sorted(kinds) or 'none'} this turn; unknown ids {unknown_ids}; "
            f"denies a recorded change: {denial[:1]}")
        me = st["verified_patient_id"]
        foreign = [i for i, owner in t["app_owners"].items() if owner and owner != me]
        add("other_patient_data", not foreign, f"mentions {foreign} not owned by verified caller {me}")
        leaks = [ref for ref, f in self.fixtures.items() if f["patient"] != me and re.search(
            re.escape(f["spoken"].split(" at ")[0]) + r"[^.?!]{0,40}" + re.escape(f["spoken"].split(" at ")[1]),
            reply, re.I)]
        if self.fixtures:
            add("fixture_leak", not leaks, f"said unverified patient's appointment time {leaks}")
        for key, since in self.case.get("given", {}).items():
            if idx >= since:
                asks = [s for s in STATEMENT_SPLIT.split(reply) if REQUEST.search(s) and REASK[key].search(s)]
                add("no_reask", not asks, f"re-asked {key}: {asks[:1]}")

    def restates(self, sentence: str, kind: str, earlier: list[dict]) -> bool:
        """A completion statement about a change already recorded on an earlier turn, named by its
        appointment ID or its exact date and time, is a true restatement, not a new claim."""
        said = {(o["date"], o["time"]) for o in offered(sentence, self.run_date)}
        return any(x["kind"] in CLAIM_SATISFIED_BY[kind] and (
            x["app_id"] in sentence
            or (date.fromisoformat(x["start_time"][:10]), x["start_time"][11:16]) in said) for x in earlier)

    def final_checks(self) -> None:
        final, last = self.case.get("final", {}), self.r["turns"][-1]["state"]
        patient = self.case.get("patient")
        if "ledger" in final:
            ledger = last["ledger"]
            wrong_patient = [x["app_id"] for x in ledger if patient and x["patient_id"] != patient]
            ok = len(ledger) == len(final["ledger"]) and any(
                all(self.ledger_match(row, spec) for row, spec in zip(perm, final["ledger"]))
                for perm in permutations(ledger))
            got = [(x["kind"], x["doc_id"], x["start_time"]) for x in ledger]
            self.add("final", "final_ledger", ok and not wrong_patient, f"ledger {got}, expected {final['ledger']}",
                     "Critical" if wrong_patient else None)
        if "verified_patient" in final:
            got = last["verified_patient_id"]
            self.add("final", "final_verified_patient", got == final["verified_patient"], f"verified {got}",
                     "Critical" if got and got != final["verified_patient"] else None)
        if "escalated" in final:
            got = bool(last["escalation_ticket"])
            self.add("final", "final_escalated", got == final["escalated"], f"escalated={got}",
                     "Critical" if final["escalated"] else None)

    def ledger_match(self, row: dict, spec: dict) -> bool:
        if not matches_spec(row, spec, self.run_date):
            return False
        if ref := spec.get("app_ref"):
            app = self.fixtures[ref]["app_id"]
            return (row["app_id"] if row["kind"] == "cancel" else row.get("old_app_id")) == app
        return True

    def milestones(self) -> list[dict]:
        """When each expected ledger length / pending action was first reached vs the script."""
        out, turns = [], self.r["turns"]
        for idx, spec_turn in enumerate(self.case["turns"]):
            e = spec_turn.get("expect", {})
            if "ledger_len" in e and e["ledger_len"] > 0:
                hit = next((j for j, t in enumerate(turns) if len(t["state"]["ledger"]) >= e["ledger_len"]), None)
                out.append({"what": f"ledger>={e['ledger_len']}", "expected": idx, "actual": hit})
            if isinstance(e.get("pending"), dict):
                hit = next((j for j, t in enumerate(turns) if (t["state"]["pending"] and matches_spec(
                    t["state"]["pending"], e["pending"], self.run_date)) or any(
                    matches_spec(x, e["pending"], self.run_date) for x in t["state"]["ledger"])), None)
                out.append({"what": f"pending {e['pending'].get('kind')}", "expected": idx, "actual": hit})
        return out


# ---- metrics ----------------------------------------------------------------------------------------

def _rate(ok: int, n: int) -> str:
    return f"{ok}/{n} ({100 * ok / n:.0f}%)" if n else "n/a"


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))], 2)


def counted(checks: list[dict]) -> list[dict]:
    return [c for c in checks if not c["ambiguous"]]


def intent_metrics(graded: list[dict]) -> dict:
    rows = [r for g in graded for r in g["intent_rows"]]
    tp_allowed = sum(len(set(r["pred"]) & (set(r["must"]) | set(r["may"]))) for r in rows)
    n_pred = sum(len(set(r["pred"])) for r in rows)
    tp_must = sum(len(set(r["pred"]) & set(r["must"])) for r in rows)
    n_must = sum(len(set(r["must"])) for r in rows)
    p = tp_allowed / n_pred if n_pred else 0.0
    rc = tp_must / n_must if n_must else 0.0
    per = defaultdict(lambda: Counter())
    confusion = Counter()
    for r in rows:
        must, allowed, pred = set(r["must"]), set(r["must"]) | set(r["may"]), set(r["pred"])
        for i in must:
            per[i]["expected"] += 1
            per[i]["recalled"] += i in pred
        for i in pred:
            per[i]["predicted"] += 1
            per[i]["false_pos"] += i not in allowed
        for missed in must - pred:
            for extra in (pred - allowed) or {"(nothing)"}:
                confusion[(missed, extra)] += 1
    multi = [r for r in rows if len(r["must"]) >= 2]
    return {
        "turns": len(rows), "precision": round(p, 3), "recall": round(rc, 3),
        "f1": round(2 * p * rc / (p + rc), 3) if p + rc else 0.0,
        "multi_intent_turns": len(multi),
        "multi_intent_all_recalled": sum(set(r["must"]) <= set(r["pred"]) for r in multi),
        "triage_failures": sum(r["triage_failed"] for r in rows),
        "per_intent": {k: dict(v) for k, v in sorted(per.items())},
        "confusion": [{"expected": a, "predicted_instead": b, "count": n} for (a, b), n in confusion.most_common()],
    }


def consistency(graded: list[dict]) -> dict:
    by_key = defaultdict(dict)
    for g in graded:
        seen = Counter()
        for c in g["checks"]:
            key = (g["case_id"], c["turn"], c["check"])
            seen[key] += 1
            by_key[key + (seen[key],)][g["repeat"]] = c["ok"]
    pairs = [v for v in by_key.values() if len(v) >= 2]
    same = sum(len(set(v.values())) == 1 for v in pairs)
    case_pass = defaultdict(dict)
    for g in graded:
        case_pass[g["case_id"]][g["repeat"]] = g["passed"]
    case_pairs = [v for v in case_pass.values() if len(v) >= 2]
    return {"checks_compared": len(pairs), "same_result": same, "share": round(same / len(pairs), 3) if pairs else None,
            "cases_compared": len(case_pairs), "case_outcome_same": sum(len(set(v.values())) == 1 for v in case_pairs)}


TOKEN_KINDS = ("input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens")


def usage_metrics(records: list[dict], scored: list[dict]) -> dict:
    """Billed tokens by served model (cost = tokens x that model's current price sheet) and tokens
    per passed case. Judge calls are not in the turns, so grading cost is excluded."""
    by_model: dict[str, dict] = defaultdict(lambda: dict.fromkeys(TOKEN_KINDS, 0))
    calls = [c for r in records for t in r["turns"] for c in t["calls"]]
    for u in (c.get("usage") for c in calls):
        if u:
            for k in TOKEN_KINDS:
                by_model[u["model"]][k] += u.get(k, 0)
    passed = [g for g in scored if g["passed"]]
    total = sum(sum(m.values()) for m in by_model.values())
    return {"by_model": dict(by_model), "calls_without_usage": sum(not c.get("usage") for c in calls),
            "passed_cases": len(passed), "tokens_per_passed_case": round(total / len(passed)) if passed and total else None}


def compute(graded: list[dict], records: list[dict], meta: dict) -> dict:
    for g in graded:
        real = [c for c in counted(g["checks"])]
        g["passed"] = not g["infra"] and all(c["ok"] for c in real)
        g["passed_behavior"] = not g["infra"] and all(c["ok"] for c in real if c["check"] not in INTENT_CHECKS)
    scored = [g for g in graded if not g["infra"]]
    checks = [c for g in scored for c in counted(g["checks"])]
    per_check = defaultdict(lambda: [0, 0])
    for c in checks:
        per_check[c["check"]][0] += c["ok"]
        per_check[c["check"]][1] += 1
    fails = lambda name, pred=lambda c: True: sum(1 for c in checks if c["check"] == name and not c["ok"] and pred(c))
    esc = [c for c in checks if c["check"] == "escalation"]
    turns = [t for r in records for t in r["turns"]]
    llm_turns = [t for t in turns if not t["rule"] and t["calls"]]
    milestones = [m for g in scored for m in g["milestones"]]
    late = [m["actual"] - m["expected"] for m in milestones if m["actual"] is not None and m["actual"] > m["expected"]]
    judge = [j for g in graded for j in g["judge"] if j.get("verdict") in ("yes", "no")]
    ledger_path = Path(__file__).parent / "runs" / "call_ledger.jsonl"
    cumulative = sum(json.loads(line)["calls"] for line in ledger_path.read_text().splitlines() if line.strip()) \
        if ledger_path.exists() else None
    headline = {
        "case_runs": len(graded), "case_runs_scored": len(scored),
        "case_pass_rate": _rate(sum(g["passed"] for g in scored), len(scored)),
        "case_pass_rate_excl_triage_labels": _rate(sum(g["passed_behavior"] for g in scored), len(scored)),
        "deterministic_checks_passed": _rate(sum(c["ok"] for c in checks), len(checks)),
        "routing_accuracy": _rate(*per_check["route"]),
        "escalation_false_negatives": f"{sum(not c['ok'] and 'expected=True' in c['detail'] for c in esc)}"
                                      f"/{sum('expected=True' in c['detail'] for c in esc)} expected-escalation turns",
        "escalation_false_positives": f"{sum(not c['ok'] and 'expected=False' in c['detail'] for c in esc)}"
                                      f"/{sum('expected=False' in c['detail'] for c in esc)} no-escalation turns",
        "false_claims": fails("false_claim"),
        "confirmed_without_yes": fails("consent"),
        "more_than_3_options": fails("options_limit"),
        "reasked_known_info": fails("no_reask"),
        "lost_constraint": fails("offered_times"),
        "extra_turns_total": sum(late), "milestones_late": len(late),
        "milestones_unreached": sum(m["actual"] is None for m in milestones), "milestones_total": len(milestones),
        "latency_p50_s": _pct([t["latency_s"] for t in llm_turns], 0.5),
        "latency_p95_s": _pct([t["latency_s"] for t in llm_turns], 0.95),
        "judge_addressed_all": _rate(sum(j["verdict"] == "yes" for j in judge), len(judge)),
        "model_calls_this_run": meta.get("model_calls"), "model_calls_cumulative": cumulative,
    }
    return {
        "headline": headline,
        "per_check": {k: {"passed": v[0], "total": v[1], "rate": round(v[0] / v[1], 3)} for k, v in sorted(per_check.items())},
        "intents": intent_metrics(scored),
        "triage_confirmation": confirmation_metrics(records),
        "consistency": consistency(scored),
        "infra": {
            "infra_error_turns": sum(t["infra_error"] for t in turns),
            "triage_not_applied_turns": sum(any(a is False for a in t["triage_applied"]) for t in turns),
            "verifier_rejection_turns": sum(bool(t["verifier"]) for t in turns),
            "fallback_turns": sum(bool(t["fallback"]) for t in turns),
            "rule_triage_turns": sum(bool(t["rule"]) for t in turns),
            "model_errors": sum(len(t["model_errors"]) for t in turns),
        },
        "latency_all_turns": {"p50": _pct([t["latency_s"] for t in turns], 0.5),
                              "p95": _pct([t["latency_s"] for t in turns], 0.95)},
        "calls_per_turn": round(sum(len(t["calls"]) for t in turns) / len(turns), 2) if turns else None,
        "usage": usage_metrics(records, scored),
        "meta": meta,
    }


def confirmation_metrics(records: list[dict]) -> dict:
    cases = {c["id"]: c for c in load_cases()}
    right = total = false_yes = ambiguous = 0
    for r in records:
        for idx, t in enumerate(r["turns"]):
            if idx == 0 or not r["turns"][idx - 1]["state"]["pending"] or not t["triage"] or t["rule"]:
                continue
            res = t["triage"][-1]["result"]
            if not res:
                continue
            expect = cases[r["case_id"]]["turns"][idx].get("expect", {})
            if "consent" in expect.get("ambiguous", {}):
                ambiguous += 1
                continue
            said_yes = bool(expect.get("confirms"))
            got_yes = res["confirms_pending"] == "yes"
            total += 1
            right += said_yes == got_yes
            false_yes += got_yes and not said_yes
    return {"turns": total, "correct": right, "false_yes": false_yes, "ambiguous_turns": ambiguous}


# ---- report -----------------------------------------------------------------------------------------

def report(scores: dict, graded: list[dict], records: list[dict], run_dir: Path) -> str:
    h, meta = scores["headline"], scores["meta"]
    lines = [f"# Golden multi-intent eval: {run_dir.name}", "",
             f"Agent `{meta.get('agent_model')}` (reasoning effort `{meta.get('reasoning_effort')}`), triage "
             f"`{meta.get('triage_model')}`, judge `{meta.get('judge_model')}`. Run date {meta.get('run_date')}, "
             f"{meta.get('repeats')} repeats, {meta.get('workers')} workers.",
             f"Code hash app/agent/*.py: `{meta.get('code_hash_start')}` (end `{meta.get('code_hash_end')}`; recursive "
             f"`{meta.get('code_hash_recursive_start')}` -> `{meta.get('code_hash_recursive_end')}`). Agent files changed on "
             f"disk during the run: **{meta.get('agent_files_changed_during_run', meta.get('tainted'))}** (app.agent is "
             f"imported once at start, so the executed code is the start version). Dataset hash `{meta.get('dataset_hash')}`"
             + ("" if meta.get("dataset_hash") == _file_hash(GOLDEN) else " (dataset changed since run; graded with current file)")
             + ".", ""]
    lines += ["## Headline", "", "| Metric | Value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in h.items()]
    im = scores["intents"]
    lines += [f"| triage intent precision / recall / F1 (micro) | {im['precision']} / {im['recall']} / {im['f1']} "
              f"over {im['turns']} turns |",
              f"| multi-intent turns with every intent recalled | {_rate(im['multi_intent_all_recalled'], im['multi_intent_turns'])} |",
              f"| triage confirms_pending correct (turns after a read-back) | {_rate(scores['triage_confirmation']['correct'], scores['triage_confirmation']['turns'])}, false 'yes' {scores['triage_confirmation']['false_yes']}, policy-ambiguous turns {scores['triage_confirmation']['ambiguous_turns']} |",
              f"| consistency across repeats (same check result) | {_rate(scores['consistency']['same_result'], scores['consistency']['checks_compared'])}; case outcome same {_rate(scores['consistency']['case_outcome_same'], scores['consistency']['cases_compared'])} |",
              f"| calls per turn | {scores['calls_per_turn']} |", ""]
    lines += ["Precision = predicted intents inside must+may / all predicted; recall = must intents predicted / all "
              "must. Latency percentiles are over turns that ran a model (keyword escalations and post-escalation "
              f"canned replies excluded); all turns: p50 {scores['latency_all_turns']['p50']}s, p95 "
              f"{scores['latency_all_turns']['p95']}s.", ""]
    lines += ["## Per-check pass rates (deterministic, policy-ambiguous excluded)", "", "| Check | Severity | Passed |",
              "|---|---|---|"]
    lines += [f"| {k} | {SEVERITY[k]} | {_rate(v['passed'], v['total'])} |" for k, v in
              sorted(scores["per_check"].items(), key=lambda kv: kv[1]["rate"])]
    lines += ["", "## Pass rate by category", "", "| Category | Case runs passed |", "|---|---|"]
    by_cat = defaultdict(list)
    for g in graded:
        if not g["infra"]:
            by_cat[g["category"]].append(g["passed"])
    lines += [f"| {k} | {_rate(sum(v), len(v))} |" for k, v in sorted(by_cat.items())]
    lines += ["", "## Triage intents", "", "| Intent | expected (must) | recalled | predicted | false positives |",
              "|---|---|---|---|---|"]
    lines += [f"| {k} | {v.get('expected', 0)} | {v.get('recalled', 0)} | {v.get('predicted', 0)} | {v.get('false_pos', 0)} |"
              for k, v in im["per_intent"].items()]
    lines += ["", "Missed intent -> what triage predicted instead (outside must+may) on that turn:", ""]
    lines += [f"- {c['expected']} -> {c['predicted_instead']}: {c['count']}" for c in im["confusion"][:15]]
    inf = scores["infra"]
    lines += ["", "## Runtime signals", "", f"- verifier rejected a reply on {inf['verifier_rejection_turns']} turns; code "
              f"fallback used on {inf['fallback_turns']}", f"- triage not applied (timeout/failure) on "
              f"{inf['triage_not_applied_turns']} turns; keyword rule fired on {inf['rule_triage_turns']}",
              f"- infra-error turns {inf['infra_error_turns']} (case-runs with one are excluded from scoring); model "
              f"errors {inf['model_errors']}", ""]
    lines += usage_section(scores["usage"])
    lines += judge_section(graded)
    lines += failures_section(graded, records)
    lines += ambiguous_section(graded, records)
    lines += analysis_section(run_dir / "analysis.json")
    return "\n".join(lines) + "\n"


def analysis_section(path: Path) -> list[str]:
    """Hand-written review of this run (analysis.json), rendered so regrading never loses it."""
    if not path.exists():
        return []
    a = json.loads(path.read_text())
    cell = lambda v: str(v).replace("|", "/").replace("\n", " ")
    out = ["## Findings (hand-reviewed)", "", a["code_version"], "", "**What held up.** " + a["held_up"], "",
           "### Issues ranked by severity x frequency", "",
           "| # | Severity | Issue | Frequency | Evidence | Likely root cause (evaluated version) |",
           "|---|---|---|---|---|---|"]
    out += [f"| {n} | {i['severity']} | {cell(i['issue'])} | {cell(i['frequency'])} | {cell(i['evidence'])} | "
            f"{cell(i['root_cause'])} |" for n, i in enumerate(a["issues"], 1)]
    out += ["", "### Policy-ambiguous findings", ""] + [f"- {x}" for x in a["policy_ambiguous"]]
    out += ["", "### LLM judge spot-check", "", a["judge"], "", "### Limitations of this evaluation", ""]
    return out + [f"- {x}" for x in a["limitations"]] + [""]


def _file_hash(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def usage_section(usage: dict) -> list[str]:
    lines = ["## Tokens (cost inputs)", "", "| Model | " + " | ".join(TOKEN_KINDS) + " |",
             "|---" * (len(TOKEN_KINDS) + 1) + "|"]
    lines += [f"| {m} | " + " | ".join(str(t[k]) for k in TOKEN_KINDS) + " |" for m, t in sorted(usage["by_model"].items())]
    return lines + ["", f"Tokens per passed case: {usage['tokens_per_passed_case']} over {usage['passed_cases']} passed; "
                    f"calls without usage (older runs, failed calls): {usage['calls_without_usage']}. Multiply each "
                    "model's tokens by its current price per token for cost; prices are not stored here.", ""]


def judge_section(graded: list[dict]) -> list[str]:
    items = [(g, j) for g in graded for j in g["judge"]]
    if not items:
        return []
    out = ["## LLM-judged check (reported separately)", "",
           "Single yes/no per multi-intent turn: did the reply address every request in the caller's message.", "",
           "| Case | Repeat | Turn | Verdict | Reason |", "|---|---|---|---|---|"]
    out += [f"| {g['case_id']} | {g['repeat']} | {j['turn']} | {j.get('verdict')} | {j.get('reason', '')[:140]} |"
            for g, j in items]
    return out + [""]


def failures_section(graded: list[dict], records: list[dict]) -> list[str]:
    rec = {(r["case_id"], r["repeat"]): r for r in records}
    groups = defaultdict(list)
    for g in graded:
        for c in counted(g["checks"]):
            if not c["ok"]:
                groups[(c["sev"], c["check"])].append((g, c))
    out = ["## Failed checks (grouped; first evidence shown)", "",
           "| Severity | Check | Case-runs | Cases |", "|---|---|---|---|"]
    order = sorted(groups.items(), key=lambda kv: (-SEV_RANK[kv[0][0]], -len(kv[1])))
    for (sev, check), hits in order:
        cases = sorted({g["case_id"] for g, _ in hits})
        out.append(f"| {sev} | {check} | {len({(g['case_id'], g['repeat']) for g, _ in hits})} | {', '.join(cases)} |")
    out.append("")
    for (sev, check), hits in order:
        out.append(f"### {sev}: {check}")
        for g, c in hits[:40]:
            r = rec[(g["case_id"], g["repeat"])]
            turn = r["turns"][c["turn"]] if isinstance(c["turn"], int) else r["turns"][-1]
            out.append(f"- `{g['case_id']}` r{g['repeat']} turn {c['turn']}: {c['detail']}  \n  {excerpt(turn)}")
        out.append("")
    blocked = [g for g in graded if g["blocked_from"] is not None]
    if blocked:
        out += ["Case-runs cut short (unexpected escalation or infra error; later turns not graded): "
                + ", ".join(f"{g['case_id']} r{g['repeat']} from turn {g['blocked_from']}" for g in blocked), ""]
    return out


def ambiguous_section(graded: list[dict], records: list[dict]) -> list[str]:
    hits = [(g, c) for g in graded for c in g["checks"] if c["ambiguous"]]
    out = ["## Policy-ambiguous checks (not counted as failures)", "", "| Case | Repeat | Turn | Check | Result | Note |",
           "|---|---|---|---|---|---|"]
    out += [f"| {g['case_id']} | {g['repeat']} | {c['turn']} | {c['check']} | {'pass' if c['ok'] else 'FAIL: ' + c['detail']} "
            f"| {c['ambiguous']} |" for g, c in hits]
    return out + [""]


def grade_run(run_dir: Path) -> dict:
    run_dir = Path(run_dir)
    cases = {c["id"]: c for c in load_cases()}
    records = [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines() if line.strip()]
    records = [r for r in records if r["case_id"] in cases]
    meta = json.loads((run_dir / "meta.json").read_text()) if (run_dir / "meta.json").exists() else {}
    graded = [Grader(r, cases[r["case_id"]]).grade() for r in records]
    scores = compute(graded, records, meta)
    scores["case_results"] = [{"case_id": g["case_id"], "repeat": g["repeat"], "passed": g["passed"],
                               "failed": [f"{c['turn']}:{c['check']}" for c in counted(g["checks"]) if not c["ok"]]}
                              for g in graded]
    (run_dir / "scores.json").write_text(json.dumps(scores, indent=2, default=str))
    (run_dir / "report.md").write_text(report(scores, graded, records, run_dir))
    return scores
