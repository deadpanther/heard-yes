"""Phone calls through LiveKit telephony: only LiveKit-signed webhooks answer, one session per call,
a cost cap, and caller ID used as a staff callback number only, never as identity or in logs."""

import asyncio
import json
import logging

import pytest
from fastapi.testclient import TestClient
from google.protobuf.json_format import MessageToJson
from livekit import api
from pydantic import SecretStr

from app.core.checks import config_errors
from app.core.config import Settings, settings
from app.main import app
from app.voice import phone
from app.voice import receiver as voice

KEY, SECRET = "APIphonetest", "phone-test-secret-0123456789abcdef"
NUMBER = "+14155550142"
ROOM = f"call-_{NUMBER}_aBcD"  # LiveKit's individual dispatch puts the caller's number in the room name


def event(kind="participant_joined", room=ROOM, sip=True, event_id="EV_1") -> api.WebhookEvent:
    participant = api.ParticipantInfo(
        identity=f"sip_{NUMBER}", attributes={"sip.phoneNumber": NUMBER},
        kind=api.ParticipantInfo.Kind.SIP if sip else api.ParticipantInfo.Kind.STANDARD)
    return api.WebhookEvent(event=kind, id=event_id, room=api.Room(name=room), participant=participant)


def signed(ev: api.WebhookEvent, secret=SECRET) -> tuple[str, str]:
    body = MessageToJson(ev)
    import base64
    import hashlib
    digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
    token = api.AccessToken(KEY, secret).with_sha256(digest).to_jwt()
    return body, token


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setattr(settings, "phone_calls_enabled", True)
    monkeypatch.setattr(settings, "livekit_api_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "livekit_api_secret", SecretStr(SECRET))
    started, stopped, hung_up = {}, [], []

    async def start(session_id, get_session, **call):
        started[session_id] = {**call, "session": get_session()}

    async def stop(session_id):
        stopped.append(session_id)
        started.pop(session_id, None)

    async def delete_room(room):
        hung_up.append(room)

    monkeypatch.setattr(voice, "start", start)
    monkeypatch.setattr(voice, "stop", stop)
    monkeypatch.setattr(voice, "running", lambda session_id: session_id in started)
    monkeypatch.setattr(phone.rooms, "delete_room", delete_room)
    for state in (phone._calls, phone._seen, phone._connecting):
        state.clear()
    yield started, stopped, hung_up
    for state in (phone._calls, phone._seen, phone._connecting):
        state.clear()


def deliver(*events):
    from app.api.routes import chat

    async def run():
        for ev in events:
            await phone.handle(ev, chat._sessions)
        await asyncio.gather(*phone._tasks)
    asyncio.run(run())


def test_a_sip_caller_gets_a_session_and_hears_the_greeting(calls, caplog):
    started, _, _ = calls
    with caplog.at_level(logging.DEBUG):
        deliver(event(), event(event_id="EV_2"))  # LiveKit retries: same room, one call
    assert len(started) == 1
    (session_id, call), = started.items()
    assert call["room"] == ROOM and call["caller"] == f"sip_{NUMBER}" and call["max_seconds"] == settings.phone_max_call_seconds
    assert call["greeting"].startswith("Thank you for calling Meridian Health")
    chat = call["session"]
    assert chat.session.conversation.transcript[0].text == call["greeting"]
    assert NUMBER not in caplog.text and ROOM not in caplog.text


def test_shutdown_stops_an_inbound_call_waiting_for_session_storage(calls, monkeypatch):
    from threading import Event
    from types import SimpleNamespace
    from app.api.routes import chat
    started, stopped, hung_up = calls
    session = chat._sessions.create()
    entered, release = Event(), Event()
    original = session.greet
    def slow_greet():
        entered.set()
        release.wait(timeout=2)
        return original()
    monkeypatch.setattr(session, 'greet', slow_greet)
    sessions = SimpleNamespace(create=lambda: session, get=lambda _:session)
    async def exercise():
        try:
            await phone.handle(event(), sessions)
            assert await asyncio.to_thread(entered.wait, 1)
            await phone.stop_pending()
        finally:
            release.set()
    asyncio.run(exercise())
    assert not started and session.session_id in stopped and ROOM in hung_up
    assert not phone._connecting and not phone._calls


def test_hangup_during_greeting_storage_does_not_start_a_receiver_later(calls, monkeypatch):
    from threading import Event
    from types import SimpleNamespace
    from app.api.routes import chat
    session = chat._sessions.create()
    entered, release = Event(), Event()
    def slow_greet():
        entered.set()
        release.wait(timeout=2)
        return 'Synthetic greeting'
    monkeypatch.setattr(session, 'greet', slow_greet)
    sessions = SimpleNamespace(create=lambda:session, get=lambda _:session)
    async def exercise():
        try:
            await phone.handle(event(), sessions)
            assert await asyncio.to_thread(entered.wait, 1)
            await phone.handle(event('participant_left', event_id='EV_left_before_greeting'), sessions)
        finally:
            release.set()
            await asyncio.gather(*list(phone._tasks))
    asyncio.run(exercise())
    assert not calls[0] and not phone._calls and not phone._connecting


def test_caller_id_is_a_staff_callback_number_never_an_identity(calls):
    started, _, _ = calls
    deliver(event())
    chat = next(iter(started.values()))["session"]
    assert chat.session.identity.claims.phone is None and NUMBER not in json.dumps(chat.session.caller_details())
    chat.escalation_queue.escalate(chat.session, "Caller wants a person.", "routine")
    assert chat.escalation_queue.tickets[-1]["caller"]["callback_number"] == NUMBER


def test_hanging_up_stops_the_receiver(calls):
    started, stopped, _ = calls
    deliver(event())
    session_id = next(iter(started))
    deliver(event("participant_left", event_id="EV_3"))
    assert stopped == [session_id] and phone._calls == {}


def test_other_rooms_and_participants_are_ignored(calls):
    started, _, _ = calls
    deliver(event(room="voice-abc", event_id="EV_4"), event(sip=False, event_id="EV_5"))
    assert started == {}


def test_calls_over_the_cap_are_hung_up(calls, monkeypatch):
    started, _, hung_up = calls
    monkeypatch.setattr(settings, "phone_max_concurrent_calls", 1)
    deliver(event(), event(room="call-_+15105550100_xyz", event_id="EV_6"))
    assert len(started) == 1 and hung_up == ["call-_+15105550100_xyz"]


def test_only_livekit_signed_webhooks_are_accepted(calls, monkeypatch):
    client = TestClient(app)
    handled = []

    async def record(ev, sessions):
        handled.append(ev.event)
    monkeypatch.setattr(phone, "handle", record)
    body, token = signed(event())
    post = lambda b, auth: client.post("/webhooks/livekit", content=b, headers={
        "Authorization": auth, "Content-Type": "application/webhook+json"})
    assert post(body, token).status_code == 200 and handled == ["participant_joined"]
    assert post(body, f"Bearer {token}").status_code == 200
    assert post(body, signed(event(), secret=SECRET[::-1])[1]).status_code == 403
    assert post(body.replace("participant_joined", "room_finished"), token).status_code == 403  # body changed
    assert post(body, "").status_code == 403
    monkeypatch.setattr(settings, "phone_calls_enabled", False)
    assert post(body, token).status_code == 404
    assert handled == ["participant_joined", "participant_joined"]


def test_phone_calls_need_the_voice_settings():
    errors = config_errors(Settings(phone_calls_enabled=True, livekit_url=None))  # not from the local .env
    assert any("PHONE_CALLS_ENABLED needs LIVEKIT_URL" in e for e in errors)
    assert any("PHONE_ROOM_PREFIX" in e for e in config_errors(Settings(phone_calls_enabled=True, phone_room_prefix="", livekit_url=None)))


# ---- the receiver on a phone call (fake LiveKit room) ---------------------------------------------

class FakeSpeaker:
    speaking = False

    def __init__(self):
        self.spoken = []

    async def speak(self, text, mark=None, on_audio=None):
        self.spoken.append(text)
        return "done"

    def interrupt(self):
        pass


def phone_receiver(monkeypatch, speaker, **call):
    """A receiver for a phone call in a fake room. Returns (receiver, room handlers, transcribed
    tracks, voice gate): the agent voice is published only when the gate is set."""
    handlers, transcribed, gate, deleted = {}, [], asyncio.Event(), []

    class FakeRoom:
        remote_participants = {}
        local_participant = type("Local", (), {"publish_data": staticmethod(lambda *a, **k: asyncio.sleep(0))})()

        def on(self, name, handler):
            handlers[name] = handler

        async def connect(self, *_):
            pass

        async def disconnect(self):
            pass

    async def publish_agent_voice(self):
        await gate.wait()
        return speaker

    async def transcribe(self, track):
        transcribed.append(track)

    async def delete_room(room):
        deleted.append(room)

    monkeypatch.setattr(voice.rtc, "Room", FakeRoom)
    monkeypatch.setattr(voice.VoiceReceiver, "_publish_agent_voice", publish_agent_voice)
    monkeypatch.setattr(voice.VoiceReceiver, "_transcribe", transcribe)
    monkeypatch.setattr(voice.rooms, "delete_room", delete_room)
    monkeypatch.setattr(voice.rooms, "agent_token", lambda room: "token")
    rec = voice.VoiceReceiver("s1", lambda: None, room=ROOM, caller=f"sip_{NUMBER}", **call)
    return rec, handlers, transcribed, gate, deleted


def audio_from(identity):
    from types import SimpleNamespace
    return (SimpleNamespace(kind=voice.rtc.TrackKind.KIND_AUDIO), None, SimpleNamespace(identity=identity))


def test_the_greeting_waits_for_both_the_callers_audio_and_the_agent_voice(monkeypatch):
    async def main():
        speaker = FakeSpeaker()
        rec, handlers, transcribed, gate, _ = phone_receiver(monkeypatch, speaker, greeting="Hello there.")
        await rec.connected
        handlers["track_subscribed"](*audio_from("someone-else"))  # not the caller: never transcribed
        handlers["track_subscribed"](*audio_from(f"sip_{NUMBER}"))  # caller audio before our voice exists
        await asyncio.sleep(0.01)
        assert speaker.spoken == [] and len(transcribed) == 1
        gate.set()
        await asyncio.sleep(0.01)
        handlers["track_subscribed"](*audio_from(f"sip_{NUMBER}"))  # a re-subscription doesn't greet twice
        await asyncio.sleep(0.01)
        assert speaker.spoken == ["Hello there."]
        await rec.close()
    asyncio.run(main())


def test_a_call_ends_at_its_time_limit_even_while_the_caller_talks(monkeypatch):
    async def main():
        rec, _, _, gate, deleted = phone_receiver(monkeypatch, FakeSpeaker(), max_seconds=0.2)
        gate.set()
        for _ in range(20):  # activity keeps the idle timer fresh
            rec._touch()
            await asyncio.sleep(0.02)
            if rec.task.done():
                break
        assert rec.task.done() and deleted == [ROOM]  # deleting the room hangs up the phone
    asyncio.run(main())


def test_a_call_without_an_agent_voice_hangs_up_instead_of_staying_silent(monkeypatch):
    async def main():
        rec, _, _, gate, deleted = phone_receiver(monkeypatch, None, greeting="Hello there.")
        gate.set()
        await asyncio.wait_for(rec.task, 1)
        assert deleted == [ROOM]
    asyncio.run(main())


# ---- live handoff to staff ------------------------------------------------------------------------

STAFF_LINE = "tel:+15550100000"


def handoff_call(monkeypatch, db, transfer_fails=False):
    """A phone receiver with a real chat session, recording what is said and transferred, in order."""
    from tests.helpers import make_session
    order, notes = [], []

    class Speaker(FakeSpeaker):
        async def speak(self, text, mark=None, on_audio=None):
            order.append(("say", text))
            return "done"

    async def transfer(room, participant, to, ringing_seconds):
        if transfer_fails:
            raise TimeoutError("nobody answered")
        order.append(("transfer", room, participant, to))

    monkeypatch.setattr(voice.rooms, "transfer", transfer)
    rec, _, _, gate, deleted = phone_receiver(monkeypatch, Speaker(), transfer_to=STAFF_LINE)
    chat, _, _ = make_session(db)
    chat.escalation_queue.note = lambda ticket, action, clinic: notes.append((ticket, action))
    rec.bridge.get_session = lambda: chat
    gate.set()
    return rec, chat, order, notes, deleted


async def turn(rec, text):
    from app.voice import timing as t
    await asyncio.sleep(0.01)  # the agent voice is published
    return await rec.bridge._turn(text, t.TurnTiming(1, {}))


def test_a_caller_who_asks_for_a_person_is_transferred_after_hearing_the_reply(monkeypatch, db):
    async def main():
        rec, chat, order, notes, deleted = handoff_call(monkeypatch, db)
        await rec.connected
        assert await turn(rec, "I want to talk to a real person.") == "done"
        ticket = chat.session.conversation.escalation_ticket
        assert [o[0] for o in order] == ["say", "say", "transfer"]
        assert ticket.replace("-", "") in order[0][1].replace(" ", "").replace("-", "")  # the reply, ticket spelled out
        assert order[1][1] == "Connecting you to our staff now. Please hold."
        assert order[2] == ("transfer", ROOM, f"sip_{NUMBER}", STAFF_LINE)
        assert notes == [(ticket, "phone_transferred")]
        assert chat.session.conversation.transcript[-1].text == "Connecting you to our staff now. Please hold."
        await turn(rec, "Hello?")  # never a second transfer
        assert [o[0] for o in order].count("transfer") == 1
        await rec.close()
    asyncio.run(main())


def test_emergencies_are_never_transferred(monkeypatch, db):
    async def main():
        rec, chat, order, _, _ = handoff_call(monkeypatch, db)
        await rec.connected
        await turn(rec, "I have chest pain and I can't breathe.")
        assert chat.session.conversation.escalation_urgency == "emergency"
        assert "911" in order[0][1] and [o[0] for o in order] == ["say"]
        await rec.close()
    asyncio.run(main())


def test_a_failed_transfer_keeps_the_call_with_a_callback(monkeypatch, db, caplog):
    async def main():
        rec, chat, order, notes, deleted = handoff_call(monkeypatch, db, transfer_fails=True)
        await rec.connected
        with caplog.at_level(logging.DEBUG):
            await turn(rec, "I want to talk to a real person.")
        ticket = chat.session.conversation.escalation_ticket
        assert "our staff will call you back" in order[-1][1] and notes == [(ticket, "phone_transfer_failed")]
        assert not rec.task.done() and deleted == []  # the call goes on
        assert NUMBER not in caplog.text and ROOM not in caplog.text
        await rec.close()
    asyncio.run(main())


def test_browser_voice_never_transfers(monkeypatch):
    async def main():
        rec, _, _, gate, _ = phone_receiver(monkeypatch, FakeSpeaker())
        assert rec.bridge.after_turn is None
        gate.set()
        await rec.close()
    asyncio.run(main())


def test_transfer_settings_are_validated():
    from app.core.checks import transfer_errors
    assert any("PHONE_CALLS_ENABLED" in e for e in transfer_errors(Settings(phone_transfer_to=STAFF_LINE)))
    assert any("tel:+" in e for e in transfer_errors(Settings(phone_calls_enabled=True, phone_transfer_to="5550100")))
    assert transfer_errors(Settings(phone_calls_enabled=True, phone_transfer_to=STAFF_LINE)) == []
    assert transfer_errors(Settings(phone_calls_enabled=True, phone_transfer_to="sip:frontdesk@pbx.example.com")) == []
