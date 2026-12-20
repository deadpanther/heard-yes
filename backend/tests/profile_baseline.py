"""Everything the clinic sends to models and callers in scripted flows on a fixed date: prompts,
tool definitions, system notes, triage inputs and replies. tests/fixtures/clinic_baseline.json
holds the capture from before business profiles existed; the clinic profile must reproduce it
byte for byte, which is the evidence that profiles changed nothing for clinics.

Regenerate only for an intended clinic change:
    uv run python -m tests.profile_baseline > tests/fixtures/clinic_baseline.json
"""

import json
import re
import sys
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from app.agent.identity import identity_note, verify_patient
from app.agent.registry import AGENTS, role_prompt
from app.agent.tools.base import ToolError
from app.agent.triage import TRIAGE_PROMPT
from app.db.database import connect, init_db
from app.db.seed import seed
from tests.helpers import StubTriage, make_orchestrator, make_session, response, text, tool_use, triaged

FIXED = datetime(2026, 11, 9, 8, 0)  # a Monday
MARIA = dict(first_name="Maria", last_name="Gonzalez", dob="1978-03-14")


class RecordingTriage(StubTriage):
    def __init__(self, results=()):
        super().__init__(results)
        self.prompts = []

    def structured(self, system, prompt, schema):
        self.prompts.append(prompt)
        return super().structured(system, prompt, schema)


def fixed_db(folder: Path) -> Path:
    path = folder / "ehr.db"
    init_db(path, seed_mock=False)
    with closing(connect(path)) as conn:
        seed(conn, today=FIXED.date())
        conn.commit()
    return path


def _session(db, script, triage):
    session, client, _ = make_session(db, script, clock=lambda: FIXED)
    session.triage_model = stub = RecordingTriage(triage)
    return session, client, stub


def _flow(session, client, stub, said: list[str]) -> dict:
    replies = [session.greet()] + [session.send(s) for s in said]
    return {"replies": replies, "triage_prompts": stub.prompts,
            "model_calls": [{"system": c["system"], "tools": c["tools"], "messages": c["messages"]} for c in client.calls]}


def _first_slot(db) -> str:
    orch, state = make_orchestrator(db, session_id="probe", clock=lambda: FIXED)
    verify_patient(state.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    return orch.next_available(doc_id="DOC-002", limit=1)[0]["start_time"]


@contextmanager
def pinned_clock():
    """Every module's clinic_now() returns FIXED (system notes print the current time)."""
    patched = [(m, m.clinic_now) for m in list(sys.modules.values())
               if getattr(m, "__name__", "").startswith("app.") and callable(getattr(m, "clinic_now", None))]
    for module, _ in patched:
        module.clinic_now = lambda: FIXED
    try:
        yield
    finally:
        for module, original in patched:
            module.clinic_now = original


def capture(folder: Path) -> dict:
    with pinned_clock():
        return _capture(folder)


def _capture(folder: Path) -> dict:
    db = fixed_db(folder)
    slot = _first_slot(db)
    out: dict = {"triage_prompt": TRIAGE_PROMPT, "role_prompts": {a.id: role_prompt(a) for a in AGENTS}}

    session, client, stub = _session(db, [
        response(tool_use("v", "verify_patient", **MARIA),
                 tool_use("p", "prepare_booking", doc_id="DOC-002", start_time=slot, reason="checkup")),
        response(text("Shall I book it?")),
        response(tool_use("c", "confirm_pending_action")),
        response(text("Done.")), response(text("Great.")),
    ], [triaged(first_name="Maria", last_name="Gonzalez", summary="Book Okafor."),
        triaged(confirms_pending="yes"),
        triaged(intents=["cancel_appointment"], summary="Cancel it."),
        triaged(intents=["cancel_appointment"], confirms_pending="yes")])
    booking = _flow(session, client, stub, ["Book Doctor Okafor's first opening for Maria Gonzalez, born March 14 1978.", "Yes."])
    app_id = session.session.scheduling.ledger[-1].app_id
    client.script += [response(tool_use("x", "prepare_cancellation", app_id=app_id)), response(text("Cancel it?")),
                      response(tool_use("y", "confirm_pending_action")), response(text("Done.")), response(text("Great."))]
    cancel = [session.send("Actually, please cancel that appointment."), session.send("Yes, cancel it.")]
    out["booking_and_cancel"] = {**booking, "cancel_replies": cancel,
                                 "model_calls": [{"system": c["system"], "tools": c["tools"], "messages": c["messages"]}
                                                 for c in client.calls]}

    session, client, stub = _session(db, [
        response(tool_use("p", "prepare_workflow_request", kind="refill",
                          payload={"medication": "my existing medicine", "pharmacy": "my pharmacy"})),
        response(text("Please confirm your request.")),
        response(tool_use("c", "confirm_workflow_request")),
        response(text("Anything else?")),
    ], [triaged(intents=["refill_request"], **MARIA), triaged(intents=["refill_request"], confirms_pending="yes")])
    out["refill"] = _flow(session, client, stub, ["I'm Maria Gonzalez, born March 14, 1978. Please request my refill.",
                                                   "Yes, please record it."])

    session, client, stub = _session(db, [response(text("Let me get someone."))], [])
    out["escalation"] = _flow(session, client, stub, ["I want to talk to a real person."])

    orch, state = make_orchestrator(db, session_id="notes", clock=lambda: FIXED)
    state.identity.claim(first_name="Maria", last_name="Gonzalez")
    notes = [identity_note(state.identity)]
    try:
        verify_patient(state.identity, "Maria", "Gonzalez", "1980-01-01", db_path=db, turn=1)
    except ToolError as error:
        notes += [str(error), identity_note(state.identity)]
    verify_patient(state.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db, turn=2)
    out["identity"] = notes + [identity_note(state.identity)]
    return out


def dumps(data: dict) -> str:
    raw = json.dumps(data, indent=1, sort_keys=True, default=lambda o: vars(o) if hasattr(o, "__dict__") else str(o))
    return re.sub(r"\b[0-9a-f]{24}(?:[0-9a-f]{8})?\b", "<random-id>", raw)  # task, session and idempotency ids


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        sys.stdout.write(dumps(capture(Path(tmp))) + "\n")
