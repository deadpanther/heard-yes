"""Deterministic caller-facing workflow claim checks. A recorded task is not a prescription or delivery."""
import re
from app.agent.state import SessionState

_TASK = re.compile(r'\bTSK-[A-Za-z0-9-]+\b')
_EXTERNAL = re.compile(
    r"\b(?:i|we)(?:'ve| have)? (?:already |just |now )?(?:sent|delivered|prescribed|refilled|approved)\b"
    r"|\byour (?:message|email|text|reminder|prescription|refill|medicine|medication)\b[^.!?]{0,60}"
    r"\b(?:was|is|has been) (?:already |just |now )?(?:sent|delivered|prescribed|refilled|approved)\b"
    r"|\b(?:dr\.? \w+|doctor(?: \w+)?|clinician|nurse|pharmacy|pharmacist|clinic|they|he|she)"
    r"(?:'s|'ve| has| have)? (?:already |just |now )?(?:sent|approved|prescribed|refilled)\b", re.I)
_NEGATION = re.compile(r"\b(?:no|not|never|nothing|cannot|can't|couldn't|hasn't|wasn't|isn't)\b", re.I)


def workflow_problems(reply: str, state: SessionState) -> list[str]:
    problems = []
    known = set(state.workflows.known_task_ids)
    problems += ['Mentions an unverified workflow reference.' for task_id in set(_TASK.findall(reply)) if task_id not in known]
    for sentence in re.split(r'(?<=[.!?])\s+', reply):
        for match in _EXTERNAL.finditer(sentence):
            if not _NEGATION.search(match.group(0)):  # a negation elsewhere ("No problem, ...") doesn't undo it
                problems.append('Claims clinical approval or external delivery. Caller tools only record review requests; no prescription or delivery receipt is available.')
    return problems
