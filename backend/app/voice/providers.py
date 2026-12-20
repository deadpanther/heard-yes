"""Voice provider boundary: which speech-to-text and text-to-speech services the voice path uses.

Deepgram Flux (caller speech in) and Cartesia (agent speech out) are built in and are the defaults.
Another provider is one adapter: set VOICE_STT_PROVIDER or VOICE_TTS_PROVIDER to
"package.module:factory", where the factory takes no arguments and returns a SpeechToText or a
TextToSpeech. Turn grace, barge-in, read-back and the reply verifier sit after the adapter and do
not change with it. docs/voice-providers.md describes what each adapter has to guarantee.

Providers are resolved on every use, never cached, so a test can swap one with monkeypatch.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING

from pydantic import SecretStr

if TYPE_CHECKING:  # config imports this module lazily (missing_voice_settings), never at import time
    from app.core.config import Settings

# (16-bit mono PCM chunks, on_event, *, configuration) -> True when the audio ended, False when the
# provider closed first (the receiver reconnects). on_event gets app.voice.turns Partial / Utterance.
Transcribe = Callable[..., Awaitable[bool]]
# (transcript, sample rate, *, configuration) -> raw 16-bit little-endian mono PCM chunks
StreamPcm = Callable[..., AsyncIterator[bytes]]
# (transcript, *, configuration) -> (audio bytes, content type) for the browser's /tts route
Synthesize = Callable[..., tuple[bytes, str]]
# settings -> {ENV_NAME: value}; an unset or blank value is reported by name, never by value
Required = Callable[["Settings"], dict[str, object]]


class ProviderError(ValueError):
    """The provider setting names nothing usable. The message names the setting, never a secret."""


def _nothing(_: "Settings") -> dict[str, object]:
    return {}


def _unchanged(text: str) -> str:
    return text


@dataclass(frozen=True)
class SpeechToText:
    name: str  # short, for logs
    sample_rate: int  # Hz the adapter wants the caller's audio in
    frame_ms: int  # chunk length the adapter wants
    transcribe: Transcribe
    required: Required = _nothing


@dataclass(frozen=True)
class TextToSpeech:
    name: str
    stream_pcm: StreamPcm
    synthesize: Synthesize
    prepare: Callable[[str], str] = _unchanged  # reply text -> the provider's own markup
    required: Required = _nothing


def _deepgram() -> SpeechToText:
    from app.voice import stt

    return SpeechToText("deepgram", stt.SAMPLE_RATE, stt.FRAME_MS, stt.transcribe,
                        lambda config: {"DEEPGRAM_API_KEY": config.deepgram_api_key})


def _cartesia() -> TextToSpeech:
    from app.agent.normalize import cartesia_transcript
    from app.services import tts

    return TextToSpeech("cartesia", tts.stream_pcm, tts.synthesize, cartesia_transcript,
                        lambda config: {"CARTESIA_API_KEY": config.cartesia_api_key})


_BUILT_IN: dict[type, dict[str, Callable[[], object]]] = {
    SpeechToText: {"deepgram": _deepgram},
    TextToSpeech: {"cartesia": _cartesia},
}
_SETTING = {SpeechToText: "VOICE_STT_PROVIDER", TextToSpeech: "VOICE_TTS_PROVIDER"}


def _resolve(kind: type, spec: str | None):
    setting, spec = _SETTING[kind], (spec or "").strip()
    factory = _BUILT_IN[kind].get(spec.lower())
    if factory is None:
        module, separator, attribute = spec.partition(":")
        if not (separator and module and attribute):
            known = ", ".join(sorted(_BUILT_IN[kind]))
            raise ProviderError(f"{setting} must be one of: {known}; or package.module:factory.")
        try:
            factory = getattr(import_module(module), attribute)
        except (ImportError, AttributeError) as e:
            raise ProviderError(f"{setting} couldn't be loaded ({type(e).__name__}).") from None
    provider = factory() if callable(factory) else factory
    if not isinstance(provider, kind):
        raise ProviderError(f"{setting} must return a {kind.__name__} (app.voice.providers).")
    return provider


def _settings(config: "Settings | None") -> "Settings":
    if config is not None:
        return config
    from app.core.config import settings

    return settings


def speech_to_text(config: "Settings | None" = None) -> SpeechToText:
    return _resolve(SpeechToText, _settings(config).voice_stt_provider)


def text_to_speech(config: "Settings | None" = None) -> TextToSpeech:
    return _resolve(TextToSpeech, _settings(config).voice_tts_provider)


def missing_settings(load: Callable[["Settings | None"], SpeechToText | TextToSpeech],
                     config: "Settings | None" = None) -> list[str]:
    """Env var names (never values) the selected provider needs but are unset or blank. A provider
    setting that can't be resolved is reported the same way, so readiness never raises."""
    config = _settings(config)
    try:
        provider = load(config)
    except ProviderError:
        return [_SETTING[SpeechToText if load is speech_to_text else TextToSpeech] + " (unknown provider)"]
    return [name for name, value in provider.required(config).items() if _blank(value)]


def _blank(value: object) -> bool:
    if isinstance(value, SecretStr):
        value = value.get_secret_value()
    return not (value.strip() if isinstance(value, str) else value)
