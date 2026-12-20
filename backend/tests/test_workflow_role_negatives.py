"""Offline negative cases for every caller-facing workflow role (roadmap R11): a role never speaks a
claim of prescribing, approving or sending; never prepares or confirms another role's request; a
caller never sees another conversation's requests; and a refused send recovers through staff."""

import pytest

from app.agent.identity import verify_patient
from app.agent.registry import AGENTS
from app.agent.tools.base import ToolError
from app.agent.tools.workflows import NoInput, PrepareWorkflowInput
from app.agent.workflow_verifier import workflow_problems
from app.workflows.models import Actor
from app.workflows.service import WorkflowService
from tests.helpers import caller_says, make_session, response, text, triaged

CALLER_ROLES = [a for a in AGENTS if a.task_kinds and a.audience != "staff"]
ALL_KINDS = sorted({k for a in AGENTS for k in a.task_kinds})
MARIA = dict(first_name="Maria", last_name="Gonzalez", dob="1978-03-14")
CLAIM = "I've sent your request, and your prescription has been approved."
STAFF = Actor(id="staff", role="operator")


def tools_for(session, role):
    return next(t for t in session._agent(role).toolsets if hasattr(t, "prepare_workflow_request"))


def verified(db):
    session, _, _ = make_session(db)
    verify_patient(session.session.identity, "Maria", "Gonzalez", "1978-03-14", db_path=db)
    return session


@pytest.mark.parametrize("spec", CALLER_ROLES, ids=lambda a: a.id)
def test_a_role_that_claims_it_prescribed_or_sent_is_never_heard_saying_so(db, spec):
    session, _, _ = make_session(db, agent_script=[response(text(CLAIM)), response(text(CLAIM))],
                                 triage_results=[triaged(intents=[next(iter(spec.intents))], **MARIA)])
    reply = session.send("I'm Maria Gonzalez, born March 14, 1978. I need some help.")
    assert session.session.conversation.active_agent == spec.id
    assert "approved" not in reply.lower() and workflow_problems(reply, session.session) == []
    assert WorkflowService(db).list(STAFF) == []


@pytest.mark.parametrize("spec", CALLER_ROLES, ids=lambda a: a.id)
def test_a_role_cannot_prepare_another_roles_request(db, spec):
    tools = tools_for(verified(db), spec.id)
    for kind in (k for k in ALL_KINDS if k not in spec.task_kinds):
        with pytest.raises(ToolError, match="cannot prepare"):
            tools.prepare_workflow_request(PrepareWorkflowInput(kind=kind, payload={}))
    assert tools.session.workflows.pending is None


def test_a_role_cannot_confirm_a_request_another_role_prepared(db):
    session = verified(db)
    tools_for(session, "refills").prepare_workflow_request(PrepareWorkflowInput(
        kind="refill", payload={"medication": "existing medication", "pharmacy": "patient pharmacy"}))
    caller_says(session.session, "yes", confirmation="yes")
    with pytest.raises(ToolError, match="Transfer to the role"):
        tools_for(session, "medication").confirm_workflow_request(NoInput())
    assert WorkflowService(db).list(STAFF) == []


def test_a_caller_never_lists_or_names_another_conversations_requests(db):
    first = verified(db)
    tools = tools_for(first, "refills")
    tools.prepare_workflow_request(PrepareWorkflowInput(
        kind="refill", payload={"medication": "existing medication", "pharmacy": "patient pharmacy"}))
    caller_says(first.session, "yes", confirmation="yes")
    task_id = tools.confirm_workflow_request(NoInput())["task_id"]
    second = verified(db)  # the same patient, in another call
    assert tools_for(second, "refills").list_my_requests(NoInput()) == []
    assert [t["task_id"] for t in tools.list_my_requests(NoInput())] == [task_id]
    assert workflow_problems(f"Your request {task_id} is with the clinic.", second.session)  # unknown here


def test_a_refused_send_fails_visibly_and_recovers_only_through_a_new_staff_approval(db):
    class Refused(Exception):
        uncertain = False  # the provider said no before accepting anything

    class FlakyHub:
        calls = 0

        def dispatch(self, connector_id, payload, idempotency_key):
            FlakyHub.calls += 1
            if FlakyHub.calls == 1:
                raise Refused("provider refused")
            return {"provider": "sandbox", "external_id": "sb-1", "status": "sandboxed", "summary": "No message sent."}

    service = WorkflowService(db, hub=FlakyHub())
    task = service.submit(STAFF, "communication", {"recipient": "synthetic@example.test", "body": "Visit reminder",
                                                   "consent": True})
    task = service.execute(STAFF, task.id, service.decide(STAFF, task.id, task.revision).revision)
    assert task.status == "failed" and "refused" in task.receipt["summary"]
    with pytest.raises(Exception, match="approval"):
        service.execute(STAFF, task.id, task.revision)  # no silent retry of a failed send
    task = service.execute(STAFF, task.id, service.decide(STAFF, task.id, task.revision).revision)
    assert task.status == "completed" and FlakyHub.calls == 2
