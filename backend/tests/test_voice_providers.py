"""Voice provider boundary: built-in defaults, an operator's own adapter by dotted path, and
readiness that names the selected provider's settings (never another provider's)."""

import asyncio
import sys
from types import ModuleType, SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agent.state import Turn
from app.api.routes import chat as chat_routes
from app.core.checks import config_errors
from app.core.config import Settings, settings
from app.main import app
from app.services import tts as tts_service
from app.voice import providers, stt
from app.voice import receiver as voice
from app.voice.speaker import AgentSpeaker
from app.voice.turns import Utterance
from tests.helpers import make_session
from tests.test_agent_speaker import RATE, FakeSource, FakeStream, pcm

client = TestClient(app)


@pytest.fixture
def adapters(monkeypatch):
    """A stand-in for an operator's own package: `my_voice:listen` and `my_voice:speak`."""
    heard, spoken = [], []

    async def transcribe(audio, on_event, *, configuration=None):
        async for chunk in audio:
            heard.append(chunk)
        await on_event(Utterance("book me in"))
        return True

    async def stream_pcm(transcript, sample_rate, *, configuration=None):
        spoken.append((transcript, sample_rate))
        yield pcm(1)

    def synthesize(transcript, *, configuration=None):
        spoken.append((transcript, None))
        return b"RIFFfake-wav", "audio/wav"

    module = ModuleType("my_voice")
    module.listen = lambda: providers.SpeechToText(
        "mine", 8000, 20, transcribe, lambda config: {"MY_STT_KEY": None})
    module.speak = lambda: providers.TextToSpeech(
        "mine", stream_pcm, synthesize, str.upper, lambda config: {"MY_TTS_KEY": " "})
    module.not_a_provider = lambda: object()
    monkeypatch.setitem(sys.modules, "my_voice", module)
    return SimpleNamespace(heard=heard, spoken=spoken)


def test_defaults_are_the_built_in_deepgram_and_cartesia_adapters():
    speech_in, speech_out = providers.speech_to_text(Settings()), providers.text_to_speech(Settings())
    assert (speech_in.name, speech_in.sample_rate, speech_in.frame_ms) == ("deepgram", stt.SAMPLE_RATE, stt.FRAME_MS)
    assert speech_in.transcribe is stt.transcribe
    assert speech_out.name == "cartesia" and speech_out.stream_pcm is tts_service.stream_pcm
    assert speech_out.prepare("Your ID is APT-00042.") == "Your ID is <spell>APT 00042</spell>."


def test_readiness_names_only_the_selected_providers_settings(adapters):
    base = dict(livekit_url="ws://localhost:7880", livekit_api_key="devkey", livekit_api_secret="secret",
                deepgram_api_key=None, cartesia_api_key=None)
    built_in = Settings(**base)
    assert built_in.missing_voice_settings() == ["DEEPGRAM_API_KEY"]
    assert built_in.missing_tts_settings() == ["CARTESIA_API_KEY"]
    own = Settings(**base, voice_stt_provider="my_voice:listen", voice_tts_provider="my_voice:speak")
    assert own.missing_voice_settings() == ["MY_STT_KEY"]
    assert own.missing_tts_settings() == ["MY_TTS_KEY"]  # blank counts as unset
    assert config_errors(own) == config_errors(built_in)  # a loadable adapter is not a startup error


@pytest.mark.parametrize("spec", ["whisper", "", "my_voice", "my_voice:", "no_such_package:listen",
                                  "my_voice:missing", "my_voice:not_a_provider", "my_voice:speak"])
def test_an_unusable_provider_setting_stops_startup_and_never_raises_in_readiness(adapters, spec):
    broken = Settings(voice_stt_provider=spec)
    with pytest.raises(providers.ProviderError, match="VOICE_STT_PROVIDER"):
        providers.speech_to_text(broken)
    assert any("VOICE_STT_PROVIDER" in error for error in config_errors(broken))
    assert "VOICE_STT_PROVIDER (unknown provider)" in broken.missing_voice_settings()
    assert Settings(voice_tts_provider="my_voice:listen").missing_tts_settings() == [
        "VOICE_TTS_PROVIDER (unknown provider)"]


def test_tts_route_speaks_through_the_selected_provider(adapters, db, monkeypatch):
    session, _, _ = make_session(db)
    monkeypatch.setitem(chat_routes._sessions, session.session_id, session)
    monkeypatch.setattr(settings, "voice_tts_provider", "my_voice:speak")
    conversation = session.session.conversation
    conversation.transcript = [*conversation.transcript, Turn("caller", "hi"), Turn("scheduling", "Nine works.")]
    res = client.post(f"/chat/sessions/{session.session_id}/tts")
    assert res.status_code == 200 and res.content == b"RIFFfake-wav" and res.headers["content-type"] == "audio/wav"
    assert adapters.spoken == [("NINE WORKS.", None)]  # the provider's own prepare(), not Cartesia markup


def test_agent_speaker_uses_the_providers_markup():
    stream = FakeStream(pcm(1))
    assert asyncio.run(AgentSpeaker(FakeSource(), stream, prepare=str.upper).speak("Hello.")) == "done"
    assert stream.seen == [("HELLO.", RATE)]


def test_receiver_feeds_the_selected_speech_to_text_at_its_own_rate(adapters, monkeypatch):
    opened, events = {}, []

    class FakeAudioStream:
        closed = False

        def __aiter__(self):
            return self._frames()

        async def _frames(self):
            for chunk in (b"\x01\x00" * 80, b"\x02\x00" * 80):
                yield SimpleNamespace(frame=SimpleNamespace(data=memoryview(chunk)))

        async def aclose(self):
            FakeAudioStream.closed = True

    def from_track(**kwargs):
        opened.update(kwargs)
        return FakeAudioStream()

    async def on_event(event):
        events.append(event)

    monkeypatch.setattr(settings, "voice_stt_provider", "my_voice:listen")
    monkeypatch.setattr(voice.rtc.AudioStream, "from_track", from_track)
    receiver = SimpleNamespace(bridge=SimpleNamespace(on_event=on_event), configuration=None, log_name="voice-test")
    asyncio.run(voice.VoiceReceiver._transcribe(receiver, track="caller-mic"))
    assert (opened["sample_rate"], opened["frame_size_ms"], opened["track"]) == (8000, 20, "caller-mic")
    assert len(adapters.heard) == 2 and events == [Utterance("book me in")] and FakeAudioStream.closed
