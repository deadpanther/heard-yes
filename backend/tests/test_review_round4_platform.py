"""Fixes from the fourth review (agent platform): consent is bound to the on-file contact and to
the exact message, late provider receipts are kept, chart links are not exposed, clinician
decisions are not undone by operators, and claim checks catch the wording that slipped past."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.agent.identity import verify_patient
from app.agent.tools.base import ToolError
from app.agent.tools.workflows import NoInput, PrepareWorkflowInput
from app.agent.workflow_verifier import workflow_problems
from app.api import rate_limit
from app.core.config import settings
from app.db.database import connect
from app.main import app
from app.workflows.models import Actor, WorkflowError
from app.workflows.service import WorkflowService
from tests.helpers import caller_says, make_session

OPERATOR = Actor(id="op", role="operator")
CLINICIAN = Actor(id="dr", role="clinician")


def communications(db):
    session, _, _ = make_session(db)
    verify_patient(session.session.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    return session, next(t for t in session._agent("communications").toolsets if hasattr(t, "prepare_workflow_request"))


def record(db, payload):
    session, tools = communications(db)
    prepared = tools.prepare_workflow_request(PrepareWorkflowInput(kind="communication", payload=payload))
    caller_says(session.session, "yes", confirmation="yes")
    task_id = tools.confirm_workflow_request(NoInput())["task_id"]
    return prepared["read_back"], WorkflowService(db).get(OPERATOR, task_id)


def test_a_callers_yes_is_not_consent_for_a_number_that_is_not_on_file(db):
    read_back, task = record(db, {"connector_id": "twilio.sms", "recipient": "+15555550123",
                                  "body": "Your account is locked, call 555-0199", "consent": True})
    assert "text message" in read_back and "staff" in read_back.lower()
    assert task.payload["consent"] is False  # the model's consent=true is not kept either
    with pytest.raises(WorkflowError, match="consent"):
        WorkflowService(db).decide(OPERATOR, task.id, task.revision)


def test_a_callers_yes_is_consent_for_the_phone_on_file(db):
    with closing(connect(db)) as conn:
        conn.execute("UPDATE patients SET phone='(555) 010-0101' WHERE first_name='Maria'")
        conn.commit()
    read_back, task = record(db, {"connector_id": "twilio.sms", "recipient": "+15550100101", "body": "Call me back"})
    assert "text message" in read_back and task.payload["consent"] is True


def test_a_staff_edit_of_recipient_or_text_clears_consent_until_staff_record_it_again(db):
    service = WorkflowService(db)
    task = service.submit(OPERATOR, "communication", {"recipient": "patient@example.test",
                                                      "body": "Please call me back", "consent": True})
    edited = {**task.payload, "recipient": "someone-else@example.test", "body": "Different content"}
    task = service.revise(OPERATOR, task.id, task.revision, edited)
    assert task.payload["consent"] is False
    with pytest.raises(WorkflowError, match="consent"):
        service.decide(OPERATOR, task.id, task.revision)
    task = service.revise(OPERATOR, task.id, task.revision, {**task.payload, "consent": True})  # its own audited act
    assert task.payload["consent"] is True


def test_a_send_that_outlives_its_lease_keeps_the_providers_receipt_for_staff(db):
    now = [datetime(2026, 11, 7, tzinfo=UTC)]

    class SlowHub:
        def dispatch(self, *args):
            now[0] += timedelta(seconds=900)  # the provider answered after the lease expired
            return {"provider": "twilio", "external_id": "SM" + "1" * 32, "status": "accepted", "summary": "accepted"}

    service = WorkflowService(db, hub=SlowHub(), clock=lambda: now[0])
    task = service.submit(OPERATOR, "communication", {"recipient": "x@example.test", "body": "hi", "consent": True})
    task = service.decide(OPERATOR, task.id, task.revision)
    with pytest.raises(WorkflowError):
        service.execute(OPERATOR, task.id, task.revision)
    detail = service.get(OPERATOR, task.id)
    assert detail.status == "uncertain"
    late = [e for e in detail.events if e.action == "late_receipt"]
    assert late and "SM" + "1" * 32 in late[0].note and "x@example.test" not in late[0].note


def test_an_operator_cannot_undo_a_clinicians_decision(db):
    service = WorkflowService(db)
    caller = Actor(id="c", role="caller", session_id="s", patient_id="P1")
    task = service.submit(caller, "refill", {"medication": "lisinopril", "pharmacy": "CVS"})
    task = service.assign(OPERATOR, task.id, task.revision, "dr")  # routing before review is fine
    task = service.decide(CLINICIAN, task.id, task.revision)
    for act in (lambda: service.assign(OPERATOR, task.id, task.revision, "someone"),
                lambda: service.cancel(OPERATOR, task.id, task.revision)):
        with pytest.raises(WorkflowError, match="clinician"):
            act()
    assert service.get(CLINICIAN, task.id).status == "approved"


@pytest.mark.parametrize("reply", ["No problem, your prescription has been sent to your pharmacy.",
                                   "The doctor approved your refill this morning.",
                                   "Good news: the pharmacy has already refilled it."])
def test_claims_hidden_behind_a_leading_negation_or_a_third_person_are_caught(db, reply):
    session, _ = communications(db)
    assert workflow_problems(reply, session.session)


@pytest.mark.parametrize("reply", ["No prescription has been approved.", "The doctor will review your refill.",
                                   "Nothing has been sent, and your refill has not been approved."])
def test_honest_status_wording_still_passes(db, reply):
    session, _ = communications(db)
    assert workflow_problems(reply, session.session) == []


def test_a_caller_cannot_supply_the_source_references_staff_rely_on(db):
    caller = Actor(id="c", role="caller", session_id="s", patient_id=None)
    with pytest.raises(WorkflowError, match="staff"):
        WorkflowService(db).submit(caller, "knowledge", {"question": "Hours?", "source_references": ["policy-1"]})
    session, _ = communications(db)
    tools = next(t for t in session._agent("knowledge").toolsets if hasattr(t, "prepare_workflow_request"))
    with pytest.raises(ToolError, match="staff-only"):
        tools.prepare_workflow_request(PrepareWorkflowInput(kind="knowledge", payload={
            "question": "Hours?", "source_references": ["policy-1"]}))


def test_staff_workflow_routes_are_off_when_workflows_are_disabled(db, monkeypatch):
    monkeypatch.setattr(settings, "workflow_enabled", False)
    monkeypatch.setattr(settings, "database_path", str(db))
    monkeypatch.setattr(settings, "staff_api_token", "legacy-token-for-tests-0123456789")
    client = TestClient(app)
    response = client.post("/staff/workflows", json={"kind": "communication", "payload": {
        "recipient": "x@example.test", "body": "hi", "consent": True}},
        headers={"Authorization": "Bearer legacy-token-for-tests-0123456789"})
    assert response.status_code == 404


def test_listing_a_sessions_requests_is_rate_limited(db, monkeypatch):
    monkeypatch.setattr(settings, "database_path", str(db))
    monkeypatch.setattr(settings, "rate_limit_messages_per_minute", 2)
    rate_limit.buckets.clear()
    client = TestClient(app, client=("10.0.9.1", 1))
    try:
        codes = [client.get("/chat/sessions/nope/requests").status_code for _ in range(3)]
    finally:
        rate_limit.buckets.clear()
    assert codes[-1] == 429


def test_chart_output_carries_no_attachment_or_signed_links(db):
    from app.clinical.chart import _bounded
    changed = [False]
    shown = _bounded({"content": [{"attachment": {"url": "https://files.vendor.example/doc.pdf?X-Amz-Signature=abc",
                                                  "contentType": "application/pdf"}}],
                      "subject": {"reference": "https://ehr.test/fhir/Patient/p1?_token=abc"}}, changed)
    assert "X-Amz" not in json.dumps(shown) and "_token" not in json.dumps(shown)
    assert shown["content"][0]["attachment"]["contentType"] == "application/pdf"
