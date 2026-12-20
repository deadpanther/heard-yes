"""Per-turn voice latency: one INFO line per caller turn with each stage's duration in ms.

Logs the session id prefix, turn number, outcome and timings only: never caller or reply text.
Headline: to_first_audio_ms, from Deepgram's EndOfTurn to the first agent audio frame captured
into the room (includes the end-of-turn grace period). That is the progress acknowledgement
("One moment.") when one played (filler: true), else the reply; reply_first_audio_ms is always
EndOfTurn to the reply's own first frame. The TTS stages (tts_request on) time the reply only;
on filler turns pre_tts_ms includes the reply waiting for the acknowledgement to finish.
Before the acknowledgement existed, to_first_audio_ms was always the reply's (now reply_first_audio_ms).
"""

import json
import logging
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Marks, in pipeline order.
EOT = "eot"  # Deepgram EndOfTurn for the caller's last words in this turn
FLUSH = "flush"  # end-of-turn grace over: the turn is queued for the agent
AGENT_START = "agent_start"  # ChatSession.send starts (triage, agents, verifier: one stage)
FILLER = "filler"  # first frame of the progress acknowledgement, while the agent is still working
AGENT_END = "agent_end"
TTS_REQUEST = "tts_request"
TTS_FIRST_BYTE = "tts_first_byte"  # first audio bytes from Cartesia
FIRST_FRAME = "first_frame"  # first 20 ms frame of the reply captured into the agent's audio track
END = "end"  # playout done / interrupted / turn finished without speech
FIRST_AUDIO = "first_audio"  # derived in summary(): the earlier of FILLER and FIRST_FRAME

# (field, from mark, to mark)
STAGES = (
    ("grace_ms", EOT, FLUSH),
    ("queue_ms", FLUSH, AGENT_START),
    ("agent_ms", AGENT_START, AGENT_END),
    ("pre_tts_ms", AGENT_END, TTS_REQUEST),
    ("tts_first_byte_ms", TTS_REQUEST, TTS_FIRST_BYTE),
    ("first_frame_ms", TTS_FIRST_BYTE, FIRST_FRAME),
    ("playout_ms", FIRST_FRAME, END),
    ("reply_first_audio_ms", EOT, FIRST_FRAME),
    ("to_first_audio_ms", EOT, FIRST_AUDIO),
)


@dataclass
class TurnTiming:
    turn: int
    marks: dict[str, float] = field(default_factory=dict)
    session: str = "-"  # session id prefix only
    agent_stages: dict = field(default_factory=dict)  # ChatSession.last_turn_timing (ms per sub-stage)

    def mark(self, name: str) -> None:
        """Record `name` now (first time only)."""
        self.marks.setdefault(name, time.monotonic())

    def summary(self, outcome: str) -> dict:
        marks = dict(self.marks)
        if audio := [marks[m] for m in (FILLER, FIRST_FRAME) if m in marks]:
            marks[FIRST_AUDIO] = min(audio)
        record: dict = {"session": self.session, "turn": self.turn, "outcome": outcome, "filler": FILLER in marks}
        for name, start, end in STAGES:
            if start in marks and end in marks:
                record[name] = round((marks[end] - marks[start]) * 1000)
        if self.agent_stages:
            record["agent_stages"] = self.agent_stages
        return record

    def log(self, outcome: str) -> None:
        record = self.summary(outcome)
        logger.info("voice_turn %s", json.dumps(record), extra={"voice_turn": record})
