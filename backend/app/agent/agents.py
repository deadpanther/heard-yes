"""Agents with a provider-neutral tool loop that supports mid-turn handoff, a pre-commit gate
(for speculative execution alongside triage) and verifier-driven corrections."""

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from app.agent.identity import identity_note
from app.agent.memory import memory_text
from app.agent.llm.base import (
    AssistantMessage, ChatModel, LLMError, Message, SystemNote, ToolCall, ToolResult,
    ToolResults, UserMessage,
)
from app.agent.prompts import scheduling_prompt, supervisor_prompt
from app.agent.state import AgentName, SchedulingState, SessionState, Turn
from app.agent.tools.base import Toolset
from app.core.clock import clinic_now
from app.profiles import active as business

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 8
ERROR_REPLY = "Sorry, I'm having trouble on my end. Could you say that again?"
REFUSAL_REPLY = "I'm sorry, I can't help with that. I can connect you with a staff member if you'd like."


def _format_turns(turns: list[Turn], session: SessionState) -> str:
    if len(turns) == 1 and turns[0].speaker == "caller":
        body = turns[0].text
    elif not turns:
        body = "(The caller is waiting for your reply.)"
    else:
        lines = "\n".join(f"{t.speaker.capitalize()}: {t.text}" for t in turns)
        body = f"Conversation since you last spoke:\n{lines}"
    # Caller-derived data (details, model-written handoff summaries) stays in the user role,
    # never in the system channel.
    details = json.dumps(session.caller_details())
    note = session.conversation.handoff_note
    extra = f"\n<handoff_summary>{note}</handoff_summary>" if note else ""
    if memory := memory_text(session):  # verified patient only
        extra += f"\n<patient_memory>{business().reword(memory)}</patient_memory>"
    if pending_workflow := session.workflows.pending:
        extra += f"\n<pending_workflow_data>{json.dumps({'kind': pending_workflow.kind, 'read_back': pending_workflow.read_back})}</pending_workflow_data>"
    return f"{body}\n\n<caller_details_on_file>{details}</caller_details_on_file>{extra}"


def _focus_note(scheduling: SchedulingState) -> str | None:
    """Doctors discussed so far, from DB rows, so references like "she" or "the other one"
    resolve across turns and agents."""
    if not scheduling.discussed_doctors:
        return None
    def label(ref) -> str:
        current = " (current focus)" if ref.doc_id == scheduling.focus_doc_id else ""
        return f"Doctor {ref.name}, {ref.specialty}, {ref.doc_id}{current}"
    recent = list(scheduling.discussed_doctors.values())[-6:]
    return "Doctors discussed so far: " + "; ".join(label(r) for r in recent) + "."


def _outbound_note(session: SessionState) -> str:
    """A call we placed. Why we called is withheld from the agent until the patient is verified, so it
    can't be said to whoever answered (a family member, a voicemail)."""
    conversation = session.conversation
    if session.identity.verified_patient_id == conversation.outbound_patient_id:
        return ("This is a call we placed, and the patient is verified. Why we called, as approved by staff: "
                f"{conversation.outbound_purpose}")
    return ("This is a call we placed to one of our patients. Before saying why we called or sharing anything, "
            "verify that you are speaking with them (name and date of birth). If it is someone else, offer to call "
            "back another time and end politely; never leave details with them.")


def _pending_note(scheduling: SchedulingState) -> str | None:
    p = scheduling.pending
    if p is None:
        return None
    hold = f" Slot held until {p.hold_expires_at}." if p.hold_expires_at else ""
    if p.hold_expires_at and p.hold_expires_at <= clinic_now().isoformat(timespec="seconds"):
        hold = " The slot hold has expired; confirming re-checks that the slot is still free."
    queued = "".join(f" Then queued (read back later, each needs its own yes): {q.kind} with Doctor "
                     f"{q.doctor_name} at {q.start_time}." for q in scheduling.queued)
    if p.declined:
        return (f"Pending {p.kind} the caller said no to (read-back: \"{p.read_back}\"): call "
                f"discard_pending_action, or prepare their new choice; it can't be confirmed.{queued}")
    return (f"Pending {p.kind} awaiting the caller's yes (read-back: \"{p.read_back}\").{hold} "
            "If they say yes, call confirm_pending_action; if no or they change their mind, "
            f"discard_pending_action.{queued}")


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def in_thread(fn: Callable, *args) -> Future:
    """Run fn on a thread of its own, so a stalled call holds only that thread and can never
    starve later calls (as a shared pool can). ponytail: process exit still waits for in-flight
    calls; agent clients have the SDK's long default timeout, so set one if shutdown ever hangs."""
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(fn, *args)
    pool.shutdown(wait=False)  # the thread exits once fn returns
    return future


class Agent:
    name: AgentName
    system_prompt: str

    def __init__(self, toolsets: list[Toolset], model: ChatModel):
        self.toolsets = toolsets
        self.model = model
        self.tools = [d for ts in toolsets for d in ts.definitions()]
        self.history: list[Message] = []  # append-only: some providers bind reasoning to it
        self.cursor = 0  # how much of the shared transcript this agent has seen
        self.call_ms: list[float] = []  # duration of each model call; the runtime resets it per turn

    def _context_note(self, session: SessionState) -> str:
        """Code-derived facts only (no caller text): safe for the system channel."""
        conversation = session.conversation
        lines = ["[System note, not from the caller]", f"Current time: {clinic_now():%A %Y-%m-%d %H:%M}"]
        for note in (identity_note(session.identity), _focus_note(session.scheduling),
                     _pending_note(session.scheduling)):
            if note:
                lines.append(note)
        if conversation.outbound_patient_id:
            lines.append(_outbound_note(session))
        if session.workflows.pending:
            lines.append("A caller workflow request is prepared. Its read-back is user-role data. Recording it requires a later yes; staff approval is separate.")
        if conversation.handoff_note:
            lines.append("You were just handed this conversation; see <handoff_summary> in the caller message.")
        if memory_text(session):
            lines.append("The verified caller has <patient_memory> from previous calls in the caller message. "
                         "Offer it as a suggestion (\"the same clinic as last time?\"); never assume it.")
        if conversation.escalation_ticket:
            urgency = conversation.escalation_urgency
            follow_up = ("This is an emergency call and safety comes first: before anything else, tell the caller "
                         "to call 911 now (988 for a mental health crisis) if they haven't." if urgency == "emergency"
                         else "Keep helping with anything else.")
            lines.append(f"Escalated to a human ({urgency}), ticket {conversation.escalation_ticket}; staff will "
                         f"follow up. {follow_up}")
        return business().reword("\n".join(lines))

    def _run_tool(self, call: ToolCall) -> ToolResult:
        toolset = next((ts for ts in self.toolsets if ts.handles(call.name)), None)
        content, is_error = (
            toolset.execute(call.name, call.input) if toolset else (f"Unknown tool {call.name}", True)
        )
        logger.info("[%s] tool %s error=%s", self.name, call.name, is_error)
        return ToolResult(call.id, content, is_error)

    def respond(
        self,
        session: SessionState,
        gate: Callable[[], bool] | None = None,
        correction: str | None = None,
        on_progress: Callable[[], None] | None = None,
    ) -> str | None:
        """Run one agent turn: catch up on the transcript, loop over tools, return reply text.

        gate: speculative turn. The first model call runs on its own thread while the gate (triage)
              decides; returning False abandons the turn at once, without waiting for that call
              (returns None, history untouched), so an escalation never waits for the agent.
        correction: verifier feedback; sent as a new user-role message instead of transcript
              catch-up, so history stays append-only.
        on_progress: called each time a model response asks for tools (the reply needs another
              call), before the tools run. Must not raise.
        Stops early (possibly with no text) if a tool requested a handoff.
        """
        conversation = session.conversation
        unseen = conversation.transcript[self.cursor:]
        opener = (f"[Verifier] {correction}" if correction else _format_turns(unseen, session))
        # Held back until the first call succeeds so a failed call leaves history valid.
        pending: list[Message] = [UserMessage(opener), SystemNote(self._context_note(session))]
        reply: AssistantMessage | None = None
        for _ in range(MAX_TOOL_ROUNDS):
            started = time.perf_counter()
            call = None
            if gate is not None:  # speculative: triage decides while the call runs
                call = in_thread(self.model.complete, self.system_prompt, self.tools, self.history + pending)
                proceed, gate = gate(), None
                if not proceed:
                    return None  # never waits for the call; its result is dropped when it lands
            try:
                completion = call.result() if call else self.model.complete(
                    self.system_prompt, self.tools, self.history + pending)
            except LLMError:
                self.call_ms.append(_ms(started))
                logger.exception("[%s] %s call failed", self.name, self.model.provider)
                return ERROR_REPLY
            self.call_ms.append(_ms(started))
            reply = completion.message
            self.history += [*pending, reply]
            pending = []
            self.cursor = len(conversation.transcript)
            conversation.handoff_note = None

            if completion.stop_reason == "refusal":
                return REFUSAL_REPLY
            if not reply.tool_calls:
                break
            if on_progress is not None:
                on_progress()
            results = []
            for request in reply.tool_calls:
                if conversation.pending_handoff:
                    results.append(ToolResult(request.id, "Skipped after transfer to another agent.", True))
                else:
                    results.append(self._run_tool(request))
            self.history.append(ToolResults(tuple(results)))
            if conversation.pending_handoff:
                break
        else:
            logger.warning("[%s] hit MAX_TOOL_ROUNDS", self.name)
            return ERROR_REPLY
        return reply.text if reply else ""


class SupervisorAgent(Agent):
    name = "supervisor"

    def __init__(self, toolsets: list[Toolset], model: ChatModel):
        self.system_prompt = supervisor_prompt(business())
        super().__init__(toolsets, model)


class SchedulingAgent(Agent):
    name = "scheduling"

    def __init__(self, toolsets: list[Toolset], model: ChatModel):
        self.system_prompt = scheduling_prompt(business())
        super().__init__(toolsets, model)


class RegisteredAgent(Agent):
    def __init__(self, spec, toolsets: list[Toolset], model: ChatModel):
        from app.agent.registry import role_prompt
        self.name = spec.id
        self.system_prompt = role_prompt(spec)
        super().__init__(toolsets, model)
