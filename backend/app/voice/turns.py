"""Deepgram Flux turn events -> live partial transcripts and one utterance per caller turn.

Flux transcripts are cumulative within a turn and EndOfTurn closes the turn, so nothing is
concatenated: each changed transcript is a partial, and the EndOfTurn transcript is sent once.
Use one aggregator per Flux connection (turn_index restarts at 0 on a new socket).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Partial:
    text: str


@dataclass(frozen=True)
class Utterance:
    text: str


class TurnAggregator:
    def __init__(self) -> None:
        self._partial = ""
        self._last_ended = -1  # turn_index of the last EndOfTurn handled

    def feed(self, event: str, turn_index: int, transcript: str) -> Partial | Utterance | None:
        text = " ".join(transcript.split())
        if turn_index <= self._last_ended:
            return None  # repeated or late message for a turn already sent
        if event == "EndOfTurn":
            self._last_ended, self._partial = turn_index, ""
            return Utterance(text) if text else None
        # StartOfTurn / Update (and EagerEndOfTurn / TurnResumed, if ever enabled): show progress.
        # Updates repeat every ~0.25s of audio even when the words haven't changed.
        if text and text != self._partial:
            self._partial = text
            return Partial(text)
        return None
