"""Shared fakes: a scripted Claude client, a scripted triage model, and session builders."""

from datetime import datetime
from types import SimpleNamespace

from app.agent.escalation import HumanEscalationQueue
from app.agent.llm.anthropic_model import AnthropicChatModel
from app.agent.llm.base import LLMError
from app.agent.orchestrator import SchedulingOrchestrator
from app.agent.runtime import ChatSession
from app.agent.session_store import SessionStore
from app.agent.state import SessionState, Turn
from app.agent.triage import TriageResult


def text(t):
    return SimpleNamespace(type="text", text=t)


def tool_use(id_, name, **input_):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=input_)


def response(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop)


class FakeClient:
    """Scripted stand-in for anthropic.Anthropic; records every request."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.script.pop(0)


class StubTriage:
    """Triage model stand-in: returns scripted results, or fails (routing then stays put)."""

    provider = "stub"

    def __init__(self, results=()):
        self.results = list(results)
        self.calls = 0

    def structured(self, system, prompt, schema):
        self.calls += 1
        self.last_prompt = prompt
        if not self.results:
            raise LLMError("no triage scripted")
        return self.results.pop(0)


def triaged(**kw) -> TriageResult:
    base = dict(intents=["book_appointment"], urgency="routine", crisis_type=None, needs_human=False,
                topic_change=False, confirms_pending="not_applicable",
                first_name=None, last_name=None, summary="Wants an appointment.")
    return TriageResult(**{**base, **kw})


def make_session(db, agent_script=(), triage_results=(), clock=datetime.now):
    client, stub = FakeClient(agent_script), StubTriage(triage_results)
    factory = lambda name: stub if name == "triage" else AnthropicChatModel(
        "claude-opus-5-5", client=client, effort="low")
    session = ChatSession(factory, db_path=db, escalation_queue=HumanEscalationQueue(), clock=clock)
    session.greet()
    return session, client, stub


def make_store(db, agent_script=(), triage_results=(), clock=datetime.now, **store_kw):
    """A SessionStore over `db` whose sessions persist and share one scripted client and triage.
    A second make_store over the same db is a server restart."""
    client, stub = FakeClient(agent_script), StubTriage(triage_results)
    factory = lambda name: stub if name == "triage" else AnthropicChatModel(
        "claude-opus-5-5", client=client, effort="low")
    store = SessionStore(db, make_session=lambda state: ChatSession(
        factory, db_path=db, escalation_queue=HumanEscalationQueue(), clock=clock, state=state, persist=True),
        **store_kw)
    return store, client, stub


class Clock:
    """Settable clock for ChatSession/orchestrator."""

    def __init__(self, now=None):
        self.now = now or datetime.now().replace(second=0, microsecond=0)

    def __call__(self):
        return self.now


def user_texts(call) -> list[str]:
    """Text of the user-role messages (catch-up, caller turns) in one recorded model request."""
    return [m["content"] for m in call["messages"] if m["role"] == "user" and isinstance(m["content"], str)]


def make_orchestrator(db, session_id="s1", clock=datetime.now):
    state = SessionState.new(session_id)
    return SchedulingOrchestrator(state.scheduling, state.identity, state.conversation, db, clock), state


def first_free_slot(db, doc_id="DOC-002", patient=("Maria", "Gonzalez", "1978-03-14")) -> str:
    """First open slot of doc_id that the patient can take once verified (the seeded schedule
    depends on the clock, so the plain first slot may clash with their own appointments)."""
    from app.agent.identity import verify_patient
    orch, state = make_orchestrator(db, session_id="slot-probe")
    verify_patient(state.identity, *patient, db_path=db)
    return orch.next_available(doc_id=doc_id, limit=1)[0]["start_time"]


def caller_says(state: SessionState, text_: str, confirmation="not_applicable") -> None:
    """Advance to the caller's next turn (as the runtime would) with a triage confirmation."""
    state.conversation.transcript = [*state.conversation.transcript, Turn("caller", text_)]
    state.conversation.confirmation = confirmation
