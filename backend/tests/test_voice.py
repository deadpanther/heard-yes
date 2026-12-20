"""Voice input, offline: Flux turn aggregation, the bridge into the real ChatSession, the voice
endpoints with LiveKit mocked, and the receiver registry. No network, no LiveKit FFI."""

import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient
from livekit import api
from pydantic import SecretStr

from app.api.routes import chat as chat_routes
from app.core.config import settings
from app.main import app
from app.schemas.chat import ChatMessageResponse
from app.voice import receiver, rooms
from app.voice.bridge import TOPIC_ERROR, TOPIC_PARTIAL, TOPIC_REPLY, TOPIC_USER, TOO_LONG, VoiceBridge
from app.voice.turns import Partial, TurnAggregator, Utterance
from tests.helpers import make_session, response, text

client = TestClient(app)  # no lifespan
# Offline JWT signing values, never provider credentials.
KEY, SECRET = "devkey", "test-secret-that-is-long-enough-for-hs256"  # gitleaks:allow


def caller_turns(session):
    return [t.text for t in session.session.conversation.transcript if t.speaker == "caller"]


# ---- turn aggregation (Flux TurnInfo -> partials + one utterance per turn) ------------------

def test_partials_grow_and_skip_repeats():
    turns = TurnAggregator()
    assert turns.feed("StartOfTurn", 0, "I") == Partial("I")
    assert turns.feed("Update", 0, "I need") == Partial("I need")
    assert turns.feed("Update", 0, " I  need ") is None  # Updates repeat with unchanged words
    assert turns.feed("Update", 0, "") is None


def test_cumulative_updates_end_in_one_utterance():
    """Flux's counterpart of nova-3 is_final fragments: cumulative updates, not pieces to join."""
    turns = TurnAggregator()
    outputs = [turns.feed(event, 0, words) for event, words in [
        ("StartOfTurn", "I'd like"), ("Update", "I'd like to book"),
        ("Update", "I'd like to book an appointment"), ("EndOfTurn", "I'd like to book an appointment.")]]
    assert [o for o in outputs if isinstance(o, Utterance)] == [Utterance("I'd like to book an appointment.")]


def test_empty_duplicate_and_late_end_of_turn_send_nothing():
    turns = TurnAggregator()
    assert turns.feed("EndOfTurn", 0, "   ") is None  # empty turn
    assert turns.feed("EndOfTurn", 1, "Yes.") == Utterance("Yes.")
    assert turns.feed("EndOfTurn", 1, "Yes.") is None  # same turn again
    assert turns.feed("Update", 1, "Yes. And") is None  # late update for a finished turn


def test_back_to_back_turns_each_send_once_in_order():
    turns = TurnAggregator()
    stream = [("StartOfTurn", 0, "Hi"), ("EndOfTurn", 0, "Hi."),
              ("StartOfTurn", 1, "Maria"), ("Update", 1, "Maria Gonzalez"), ("EndOfTurn", 1, "Maria Gonzalez.")]
    utterances = [o.text for o in (turns.feed(*m) for m in stream) if isinstance(o, Utterance)]
    assert utterances == ["Hi.", "Maria Gonzalez."]


# ---- bridge: utterances -> the real ChatSession, in order ---------------------------------

def run_bridge(session, messages, replies_expected):
    """Feed Flux-like TurnInfo messages through aggregator + bridge; collect published data."""
    published = []

    async def main():
        done = asyncio.Event()

        async def publish(topic, payload):
            published.append((topic, payload))
            if sum(t in (TOPIC_REPLY, TOPIC_ERROR) for t, _ in published) == replies_expected:
                done.set()

        bridge = VoiceBridge(lambda: session, publish)
        worker = asyncio.create_task(bridge.run())
        turns = TurnAggregator()
        for m in messages:
            if event := turns.feed(m.event, m.turn_index, m.transcript):
                await bridge.on_event(event)
        await asyncio.wait_for(done.wait(), 10)
        worker.cancel()

    asyncio.run(main())
    return published


def turn(event, index, transcript):
    return SimpleNamespace(event=event, turn_index=index, transcript=transcript)


def test_bridge_sends_each_utterance_once_through_chat_session(db):
    session, llm, _ = make_session(db, [response(text("Happy to help. What's your name?")),
                                        response(text("Thanks, Maria. What do you need today?"))])
    published = run_bridge(session, [
        turn("StartOfTurn", 0, "I need"), turn("Update", 0, "I need help"), turn("Update", 0, "I need help"),
        turn("EndOfTurn", 0, "I need help."),
        turn("StartOfTurn", 1, "Maria"), turn("EndOfTurn", 1, "Maria Gonzalez."),
    ], replies_expected=2)

    assert caller_turns(session) == ["I need help.", "Maria Gonzalez."]  # one send per utterance
    assert len(llm.calls) == 2
    assert [p["text"] for t, p in published if t == TOPIC_USER] == ["I need help.", "Maria Gonzalez."]
    assert [p["text"] for t, p in published if t == TOPIC_PARTIAL] == ["I need", "I need help", "Maria"]
    replies = [p["reply"] for t, p in published if t == TOPIC_REPLY]
    assert replies == ["Happy to help. What's your name?", "Thanks, Maria. What do you need today?"]


def test_bridge_reports_a_too_long_utterance_and_keeps_going(db):
    session, _, _ = make_session(db, [response(text("Sure, go ahead."))])
    published = run_bridge(session, [turn("EndOfTurn", 0, "word " * 500), turn("EndOfTurn", 1, "Okay.")],
                           replies_expected=2)
    assert (TOPIC_ERROR, {"message": TOO_LONG}) in published
    assert caller_turns(session) == ["Okay."]
    assert [p["reply"] for t, p in published if t == TOPIC_REPLY] == ["Sure, go ahead."]


def test_voice_reply_payload_matches_text_route(db, monkeypatch):
    script = [response(text("We have two dermatologists."))]
    typed, _, _ = make_session(db, script)
    spoken, _, _ = make_session(db, list(script))
    monkeypatch.setitem(chat_routes._sessions, typed.session_id, typed)
    said = "Which dermatologists do you have?"

    body = client.post(f"/chat/sessions/{typed.session_id}/messages", json={"message": said}).json()
    payload = next(p for t, p in run_bridge(spoken, [turn("EndOfTurn", 0, said)], 1) if t == TOPIC_REPLY)

    assert ChatMessageResponse.model_validate(payload).model_dump(mode="json") == payload
    assert {**payload, "session_id": "x"} == {**body, "session_id": "x"}


# ---- endpoints ---------------------------------------------------------------------

def configure_voice(monkeypatch):
    for name, value in [("livekit_url", "ws://livekit.test:7880"), ("livekit_api_key", SecretStr(KEY)),
                        ("livekit_api_secret", SecretStr(SECRET)), ("deepgram_api_key", SecretStr("dg"))]:
        monkeypatch.setattr(settings, name, value)


def fake_voice(monkeypatch, fail=False):
    calls = []

    async def ensure_room(room, *, idle_timeout=None):
        assert idle_timeout is not None and idle_timeout > 0
        calls.append(("ensure", room))
        if fail:
            raise ConnectionError("livekit down")

    async def start(session_id, get_session, *, configuration):
        assert configuration == get_session().profile.configuration
        calls.append(("start", session_id, get_session()))

    async def stop(session_id):
        calls.append(("stop", session_id))

    monkeypatch.setattr(rooms, "ensure_room", ensure_room)
    monkeypatch.setattr(receiver, "start", start)
    monkeypatch.setattr(receiver, "stop", stop)
    return calls


def new_session_id():
    return client.post("/chat/sessions").json()["session_id"]


def test_voice_unknown_session_404(monkeypatch):
    configure_voice(monkeypatch)
    fake_voice(monkeypatch)
    assert client.post("/chat/sessions/nope/voice").status_code == 404
    assert client.delete("/chat/sessions/nope/voice").status_code == 404


def test_voice_without_credentials_503_and_text_still_works(db, monkeypatch):
    configure_voice(monkeypatch)
    monkeypatch.setattr(settings, "livekit_api_secret", SecretStr(""))  # empty .env value = unset
    monkeypatch.setattr(settings, "deepgram_api_key", None)
    calls = fake_voice(monkeypatch)
    session, _, _ = make_session(db, [response(text("Happy to help."))])
    monkeypatch.setitem(chat_routes._sessions, session.session_id, session)

    res = client.post(f"/chat/sessions/{session.session_id}/voice")
    assert res.status_code == 503
    assert "LIVEKIT_API_SECRET" in res.json()["detail"] and "DEEPGRAM_API_KEY" in res.json()["detail"]
    assert "dg" not in res.json()["detail"] and calls == []
    typed = client.post(f"/chat/sessions/{session.session_id}/messages", json={"message": "Hi there"})
    assert typed.status_code == 200 and typed.json()["reply"] == "Happy to help."


def test_voice_start_returns_scoped_caller_token(monkeypatch):
    configure_voice(monkeypatch)
    calls = fake_voice(monkeypatch)
    sid = new_session_id()
    body = client.post(f"/chat/sessions/{sid}/voice").json()

    assert body["room"] == rooms.room_name(sid) and body["livekit_url"] == "ws://livekit.test:7880"
    assert calls == [("ensure", body["room"]), ("start", sid, chat_routes._sessions[sid])]  # same ChatSession
    claims = api.TokenVerifier(KEY, SECRET).verify(body["token"])
    assert claims.identity == rooms.CALLER_IDENTITY
    video = claims.video
    assert video.room == body["room"] and video.room_join and not video.hidden
    assert video.can_publish_sources == ["microphone"] and video.can_publish_data is False

    assert client.delete(f"/chat/sessions/{sid}/voice").status_code == 204
    assert calls[-1] == ("stop", sid)


def test_voice_start_502_when_livekit_unreachable(monkeypatch):
    configure_voice(monkeypatch)
    calls = fake_voice(monkeypatch, fail=True)
    sid = new_session_id()
    res = client.post(f"/chat/sessions/{sid}/voice")
    assert res.status_code == 502 and "token" not in res.json()
    assert calls[-1] == ("stop", sid)


def test_agent_token_is_visible_and_publishes_voice_and_data(monkeypatch):
    configure_voice(monkeypatch)
    claims = api.TokenVerifier(KEY, SECRET).verify(rooms.agent_token("voice-x"))
    assert claims.identity == rooms.AGENT_IDENTITY and not claims.video.hidden and claims.video.can_publish_data
    assert claims.video.room == "voice-x" and claims.video.can_publish
    assert claims.video.can_publish_sources == ["microphone"]


# ---- receiver registry: idempotent start, clean stop ------------------------------------

def test_shutdown_waits_for_a_receiver_already_removed_while_closing(monkeypatch):
    async def exercise():
        release = asyncio.Event()
        class ClosingReceiver:
            def __init__(self, *args):
                self.connected = asyncio.get_running_loop().create_future()
                self.connected.set_result(None)
                self.task = asyncio.create_task(release.wait())
            async def close(self):
                pass  # like a still-joining receiver: returns while its task remains alive
        monkeypatch.setattr(receiver, 'VoiceReceiver', ClosingReceiver)
        await receiver.start('closing-runtime', lambda: None)
        await receiver.stop('closing-runtime')
        assert 'closing-runtime' not in receiver._receivers
        shutdown = asyncio.create_task(receiver.stop_all())
        await asyncio.sleep(0)
        assert not shutdown.done()
        release.set()
        await shutdown
        assert not receiver._receiver_tasks
    asyncio.run(exercise())


def test_receiver_start_is_idempotent_and_stop_closes(monkeypatch):
    made = []

    class FakeReceiver:
        def __init__(self, session_id, get_session):
            made.append(self)
            self.closed = False
            self.connected = asyncio.get_running_loop().create_future()
            self.connected.set_result(None)
            self.task = asyncio.create_task(asyncio.sleep(3600))

        async def close(self):
            self.closed = True
            self.task.cancel()

    monkeypatch.setattr(receiver, "VoiceReceiver", FakeReceiver)

    async def main():
        await asyncio.gather(receiver.start("s1", None), receiver.start("s1", None))
        await receiver.start("s1", None)
        assert len(made) == 1 and receiver._receivers["s1"] is made[0]
        await receiver.stop_all()
        assert made[0].closed and receiver._receivers == {}
        await receiver.stop("s1")  # already stopped: no-op

    asyncio.run(main())


def test_slow_tool_stop_still_leaves_and_deletes_room_after_draining(monkeypatch):
    from threading import Event
    from app.agent.state import SessionState
    configure_voice(monkeypatch)
    monkeypatch.setattr(receiver, 'CLEANUP_TIMEOUT_SECONDS', 0.02)
    entered, release = Event(), Event()
    events = []
    class FakeRoom:
        remote_participants = {}
        def on(self, *args):
            pass
        async def connect(self, *args):
            pass
        async def disconnect(self):
            events.append('disconnect')
    async def no_speaker(self):
        return None
    async def delete_room(room):
        events.append('delete_room')
    def send(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        events.append('send_done')
        return 'Synthetic reply'
    state = SessionState.new('slow-tool-cleanup')
    chat = SimpleNamespace(session=state, session_id=state.conversation.session_id,
                           last_turn_timing={}, send=send)
    monkeypatch.setattr(receiver.rtc, 'Room', FakeRoom)
    monkeypatch.setattr(receiver.VoiceReceiver, '_publish_agent_voice', no_speaker)
    monkeypatch.setattr(rooms, 'delete_room', delete_room)
    async def exercise():
        try:
            await receiver.start(chat.session_id, lambda: chat)
            running = receiver._receivers[chat.session_id]
            await running.bridge.on_event(Utterance('Synthetic request'))
            assert await asyncio.to_thread(entered.wait, 1)
            await receiver.stop(chat.session_id)  # timeout cancels _run while its cleanup drains send
            assert not running.task.done() and events == []
            release.set()
            await receiver.stop_all()
            assert running.task.cancelled() and events == ['send_done', 'disconnect', 'delete_room']
        finally:
            release.set()
            await receiver.stop_all()
    asyncio.run(exercise())


def test_join_timeout_never_cancels_the_livekit_connect(monkeypatch):
    """The 502 path: the join times out, the route stops voice, and LiveKit's own retry lands later.
    livekit-rtc can't abort a join: a connect() cancelled mid-flight that later succeeds makes its FFI
    panic and SIGTERM the whole backend. So stop() must let the join finish, then leave and delete."""
    configure_voice(monkeypatch)
    events = []

    async def delete_room(room):
        events.append(("deleted", room))

    monkeypatch.setattr(rooms, "delete_room", delete_room)
    monkeypatch.setattr(receiver, "CONNECT_TIMEOUT_SECONDS", 0.05)

    async def main():
        release = asyncio.Event()

        class FakeRoom:
            remote_participants = {}

            def on(self, *_):
                pass

            async def connect(self, *_):
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    events.append("connect cancelled")
                    raise
                events.append("joined")

            async def disconnect(self):
                events.append("left")

        monkeypatch.setattr(receiver.rtc, "Room", FakeRoom)
        try:
            await receiver.start("s1", lambda: None)
            raise AssertionError("start() should time out")
        except TimeoutError as e:
            assert "voice-s1" in str(e)  # the route logs this; a bare TimeoutError() said nothing
        task = receiver._receivers["s1"].task
        await asyncio.wait_for(receiver.stop("s1"), 1)  # returns without waiting out the join
        assert events == [] and not task.done()
        release.set()  # LiveKit's retry succeeds after we gave up
        await asyncio.wait_for(task, 1)
        assert events == ["joined", "left", ("deleted", rooms.room_name("s1"))]

    asyncio.run(main())


def test_room_name_does_not_reveal_the_session_id():
    name = rooms.room_name("secret-session-id")
    assert "secret" not in name and name == rooms.room_name("secret-session-id") and len(name) <= 64

