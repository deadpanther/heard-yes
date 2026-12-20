"""A backchannel ("Okay.", "Mm-hmm.") said over the progress acknowledgement is not a turn: the reply
the caller is waiting for still plays. Anything more, or a backchannel outside that window, is a turn
as before (over a reply it still barges in, so a read-back cut off by "Okay." stays unheard)."""

import asyncio
import time

import pytest

from app.core.config import settings
from app.voice.bridge import _BACKCHANNEL, FILLERS, TOPIC_PARTIAL, TOPIC_USER
from app.voice.turns import Partial, Utterance
from tests.helpers import make_session, response, text
from tests.test_agent_speaker import pcm
from tests.test_barge_in import tts_states, wait_for
from tests.test_voice_filler import LOOKUP, REPLY, HeldFillerStream, replies, slow_model, voice

QUESTION = "When are you open?"
LATER = "We're open Tuesdays too."


@pytest.mark.parametrize("said", ["Okay.", "OK", "ok!", "Mm-hmm.", "mhm", "Mhmm", "Hmm.", "Uh-huh.", "Okay, thanks!",
                                  "Yes, thank you.", "All right.", "Alright, got it.", "Sure.", "Yeah. Yep.",
                                  "Great, perfect.", "Cool.", "No problem."])
def test_backchannels(said):
    assert _BACKCHANNEL.fullmatch(said)


@pytest.mark.parametrize("said", ["", "No.", "Wait.", "Hold on.", "Stop.", "Okay, and Tuesday?", "Okay?",
                                  "Yes, book it.", "Thanks, but what about Friday?", "Okay no wait."])
def test_not_backchannels(said):
    assert not _BACKCHANNEL.fullmatch(said)


@pytest.mark.parametrize("words", ["okay " * 24, "yeah, " * 24, "mm hmm " * 24])
def test_backchannel_match_is_linear(words):
    """It runs on the shared event loop: a long almost-backchannel must not backtrack exponentially."""
    started = time.perf_counter()
    assert not _BACKCHANNEL.fullmatch(words + "wait")
    assert time.perf_counter() - started < 0.5


def users(published):
    return [p["text"] for topic, p in published if topic == TOPIC_USER]


def partials(published):
    return [p["text"] for topic, p in published if topic == TOPIC_PARTIAL]


class LongReply:
    """Cartesia stand-in: the acknowledgement plays at once; a reply talks until `release`."""

    def __init__(self):
        self.release, self.seen = asyncio.Event(), []

    async def __call__(self, transcript, rate):
        self.seen.append(transcript)
        yield pcm(1)
        if transcript not in FILLERS:
            await self.release.wait()


def caller_says(db, *said, when, stream=None, partial=None):
    """A tool-using voice turn ("One moment." first). The caller says each of `said` (after the live
    `partial`, if given) once `when(published)` holds. Returns what was published, the stream and
    model calls."""
    session, client, _ = make_session(db, [LOOKUP, response(text(REPLY)), response(text(LATER))])
    slow_model(client)
    stream = stream or HeldFillerStream()

    async def main():
        bridge, published = voice(session, stream)
        worker = asyncio.create_task(bridge.run())
        await bridge.on_event(Utterance(QUESTION))
        await wait_for(published, when)
        if partial:
            await bridge.on_event(Partial(partial))
        for words in said:
            await bridge.on_event(Utterance(words))
        stream.release.set()
        idle = lambda p: replies(p) and bridge._current is None and bridge._utterances.empty() and not bridge._held
        await wait_for(published, idle)
        worker.cancel()
        return published

    return asyncio.run(main()), stream, client


def filler_playing(published):
    return "speaking" in tts_states(published)


def reply_waits_on_filler(published):
    return filler_playing(published) and replies(published)


@pytest.mark.parametrize("said,when", [("Okay.", filler_playing), ("Mm-hmm.", filler_playing),
                                       ("Thank you!", filler_playing), ("Okay.", reply_waits_on_filler)])
def test_backchannel_during_the_acknowledgement_is_not_a_turn(db, said, when):
    published, stream, client = caller_says(db, said, when=when)
    assert stream.seen == [FILLERS[0], REPLY]  # the acknowledgement finished, then the reply played
    assert tts_states(published) == ["speaking", "done", "speaking", "done"]
    assert users(published) == [QUESTION] and len(client.calls) == 2  # no new turn
    assert partials(published)[-1] == ""  # the browser's live line is cleared


@pytest.mark.parametrize("when", [filler_playing, reply_waits_on_filler])
def test_partial_barge_in_then_backchannel_still_plays_the_reply(db, when):
    published, stream, _ = caller_says(db, "Okay.", partial="Okay", when=when)
    assert stream.seen == [FILLERS[0], REPLY]
    assert tts_states(published) == ["speaking", "interrupted", "speaking", "done"]  # only the filler was cut
    assert users(published) == [QUESTION] and partials(published) == ["Okay", ""]


@pytest.mark.parametrize("said", ["Okay, and Tuesday?", "No.", "Wait."])
def test_more_than_a_backchannel_during_the_acknowledgement_is_a_turn(db, said):
    published, stream, _ = caller_says(db, said, when=filler_playing)
    assert stream.seen == [FILLERS[0], LATER]
    assert tts_states(published) == ["speaking", "interrupted", "skipped", "speaking", "done"]
    assert users(published) == [QUESTION, said] and replies(published) == [REPLY, LATER]


@pytest.mark.parametrize("said", [("And Tuesday?", "Okay."), ("No", "problem"), ("Thank", "you")])
def test_backchannel_after_held_words_joins_their_turn(db, monkeypatch, said):
    """Held words already moved the caller on (the reply will be skipped): what follows joins their
    turn, even when together they read as a backchannel ("No" + "problem"), so the caller is answered."""
    monkeypatch.setattr(settings, "turn_end_grace_ms", 150)
    published, stream, _ = caller_says(db, *said, when=filler_playing)
    assert stream.seen == [FILLERS[0], LATER] and tts_states(published) == ["speaking", "interrupted", "skipped",
                                                                            "speaking", "done"]
    assert users(published) == [QUESTION, " ".join(said)]


def test_backchannel_over_the_reply_still_barges_in(db):
    published, stream, _ = caller_says(db, "Okay.", stream=LongReply(),
                                       when=lambda p: tts_states(p) == ["speaking", "done", "speaking"])
    assert stream.seen == [FILLERS[0], REPLY, LATER]
    assert tts_states(published) == ["speaking", "done", "speaking", "interrupted", "speaking", "done"]
    assert users(published) == [QUESTION, "Okay."]


def test_backchannel_before_any_acknowledgement_is_a_turn(db):
    published, stream, _ = caller_says(db, "Okay.", when=lambda p: True)  # while the first model call runs
    assert stream.seen == [LATER] and tts_states(published) == ["skipped", "speaking", "done"]
    assert users(published) == [QUESTION, "Okay."]
