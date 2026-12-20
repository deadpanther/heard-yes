# Choose or add a voice provider

Voice is optional. Text chat works without it. When voice is on, a caller's turn takes this path:

```text
caller audio in a LiveKit room
  -> speech-to-text adapter      (decides when the caller has finished)
  -> the same ChatSession typed chat uses
  -> text-to-speech adapter
  -> agent audio track in the room
```

The assistant reads and writes text only. The read-back, the caller's later yes and the reply
verifier all check text, so an appointment change follows the same rules typed or spoken.
Turn grace, barge-in and the progress acknowledgement sit in `backend/app/voice/bridge.py`,
after the adapters, and do not change when a provider does.

## What ships

| Role | Built in | Settings |
|---|---|---|
| Room and WebRTC transport | LiveKit, self-hosted or LiveKit Cloud | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` |
| Speech in | Deepgram Flux, which also ends the caller's turn | `VOICE_STT_PROVIDER=deepgram`, `DEEPGRAM_API_KEY`, `DEEPGRAM_MODEL`, `DEEPGRAM_EOT_THRESHOLD`, `DEEPGRAM_EOT_TIMEOUT_MS` |
| Speech out | Cartesia Sonic | `VOICE_TTS_PROVIDER=cartesia`, `CARTESIA_API_KEY`, `CARTESIA_MODEL`, `CARTESIA_VOICE_ID` |

Without speech out, the browser speaks replies itself. A phone call has no browser, so phone
calls need speech out.

These two adapters are the only ones exercised by this repository's tests and manual checks.
Each provider bills separately. The transport is not pluggable: the receiver, phone calls and
staff handoff use LiveKit rooms directly.

## Use your own provider

Write one adapter in a package the backend can import, then name its factory in `backend/.env`:

```sh
VOICE_STT_PROVIDER=my_voice.adapters:listen
VOICE_TTS_PROVIDER=my_voice.adapters:speak
```

A factory takes no arguments and returns a `SpeechToText` or a `TextToSpeech` from
`backend/app/voice/providers.py`:

```python
from app.services.tts import TTSError, TTSUnavailable
from app.voice.providers import SpeechToText, TextToSpeech
from app.voice.turns import Partial, Utterance


async def transcribe(audio, on_event, *, configuration=None) -> bool:
    async for chunk in audio:          # 16-bit mono PCM at the rate and frame size you asked for
        ...                            # send to your provider
        await on_event(Partial("which doctors do"))            # words so far in this turn
    await on_event(Utterance("Which doctors do you have?"))    # once, when the turn has ended
    return True                        # the caller's audio ended; False: you closed first, reconnect


async def stream_pcm(transcript, sample_rate, *, configuration=None):
    yield b"..."                       # raw 16-bit little-endian mono PCM, as it is generated


def synthesize(transcript, *, configuration=None) -> tuple[bytes, str]:
    return b"...", "audio/mpeg"        # one whole reply for the browser's /tts route


def listen() -> SpeechToText:
    return SpeechToText("mine", sample_rate=16000, frame_ms=20, transcribe=transcribe,
                        required=lambda config: {"MY_STT_KEY": ...})


def speak() -> TextToSpeech:
    return TextToSpeech("mine", stream_pcm, synthesize,
                        required=lambda config: {"MY_TTS_KEY": ...})
```

Startup refuses an unknown provider name, a factory that cannot be imported, or one that returns
the wrong type. `GET /ready` lists the names from `required` that are unset under
`optional_missing`, never their values.

The setting is read from the environment for the whole deployment. It is not part of the admin
view, and it loads code, so treat it like any other operator-controlled dependency.

## What an adapter has to guarantee

Speech in:

- **One `Utterance` per finished caller turn.** The adapter owns end-of-turn detection. The bridge
  then waits a short grace period and joins a continued sentence, but it never turns partial words into a turn.
  A provider that only transcribes needs a turn detector inside its adapter.
- **`Partial` text is cumulative within the turn.** The bridge uses it to stop the agent when the
  caller cuts in, so partials have to arrive while the caller is still speaking.
- **Return `True` only when the caller's audio ended.** Return `False` when the provider closed
  first; raise when it could not connect. The receiver retries and then tells the caller to type.
- **Never log caller words, and keep credentials out of exception messages.** The receiver logs
  the exception type only.

Speech out:

- **Stream raw 16-bit little-endian mono PCM at the sample rate passed in.** Playback starts on
  the first chunk.
- **Stop generating when the iterator is closed.** Barge-in closes it mid-reply.
- **Raise `TTSUnavailable` when not configured and `TTSError` on failure.** Their messages must
  not contain the transcript or a key. On either, the browser speaks the reply itself.
- **`prepare` is optional.** It turns reply text into your provider's markup. The Cartesia adapter
  uses it to spell appointment IDs.

`configuration` is the saved per-conversation tuning from the admin view. Its end-of-turn and
voice fields are named for the built-in providers; your adapter may read or ignore them.
`DEEPGRAM_EOT_TIMEOUT_MS` also bounds how long the bridge holds unfinished caller words, whichever
adapter is selected.

## Check an adapter

```sh
cd backend
uv run pytest -q tests/test_voice_providers.py tests/test_agent_speaker.py tests/test_barge_in.py
```

`tests/test_voice_providers.py` shows a complete stand-in adapter loaded by dotted path. These
tests are offline. A real call through your provider is a separate, billed check: run it against
the fictional records, try a cut-in during a read-back, and read the `voice_turn` log line for
`to_first_audio_ms`.

## Recent voice developments and what they mean here

Reviewed December 20, 2026. Figures are the vendors' own claims. None of these models or services
has been run against this repository.

| Development | Source | Relevance |
|---|---|---|
| End-of-turn detection now reads the caller's audio, not only silence or text. LiveKit's Turn Detector v1.1 reports ending turns 15 to 34% sooner than v1 at the same false-interruption rate, with an open-weight `v1.1-mini` that runs on CPU from audio alone. Inworld pairs its Realtime STT-1.5 with SAVA, an open-source speech and turn detection model. | [LiveKit](https://livekit.io/blog/turn-detector-v1-1), [Inworld](https://inworld.ai/blog/introducing-realtime-stt-1-5) | The built-in path relies on Deepgram Flux for end of turn, plus a text heuristic that waits longer after a trailing "and" or "um". An adapter for a transcription-only provider can now carry an open turn model. Check each model's licence before bundling it. |
| Interruption detectors separate a real interruption from a backchannel such as "mm-hmm". LiveKit Agents 1.9.4 added a hook for custom detectors. | [LiveKit Agents 1.9.4](https://github.com/livekit/agents/releases/tag/livekit-agents%401.9.4) | Here a caller's first word stops the agent (`BARGE_IN_MIN_WORDS=1`). A backchannel is ignored only until the reply starts; over the reply it stops the agent like any other word. An audio-based detector is the likely next improvement to barge-in. |
| Speech-to-speech and full-duplex models take audio in and produce audio out, handling turns and barge-in themselves: Amazon Nova 2.5 Sonic, Meta Muse Realtime Voice, Soniox Omnio and the open-weight Fish Audio Realtime1-Mini. | [AWS](https://aws.amazon.com/about-aws/whats-new/2026/10/amazon-nova-2.5-Sonic), [LiveKit Agents 1.9.5](https://github.com/livekit/agents/releases/tag/livekit-agents%401.9.5), [Pipecat 1.19.0](https://github.com/pipecat-ai/pipecat/releases/tag/v1.19.0), [Fish Audio](https://fish.audio/id/blog/fish-audio-realtime1-mini/) | Not adopted for appointment changes. Such a model replaces speech in, the language model and speech out together, which leaves the read-back and the reply verifier no text to check. |
| Streaming speech-to-text keeps gaining built-in turn prediction and falling in price. Pipecat 1.19.0 added opt-in turn prediction for ElevenLabs Scribe v3 Live; Inworld lists Realtime STT-1.5 at $0.10 per hour of audio. | [Pipecat 1.19.0](https://github.com/pipecat-ai/pipecat/releases/tag/v1.19.0), [Inworld](https://inworld.ai/blog/introducing-realtime-stt-1-5) | The reason for the adapter boundary: operators can change speech providers without touching the booking rules. |
| LiveKit Agents 1.9.5 fixed telemetry redaction that could export customer key terms in logs. | [LiveKit Agents 1.9.5](https://github.com/livekit/agents/releases/tag/livekit-agents%401.9.5) | This project uses the LiveKit room SDK, not LiveKit Agents, so that fix does not apply. The same rule does: an adapter must not log caller words. |

The [ecosystem research](ecosystem-research.md) still recommends one measured comparison between
this bridge and LiveKit Agents before any migration. The adapter boundary does not replace that
comparison; it lets a single provider be tried without one.
