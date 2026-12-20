"""Cartesia text-to-speech: one assistant reply in, audio out.

- synthesize(): MP3 for the browser's /tts route (REST "bytes": https://docs.cartesia.ai/api-reference/tts/bytes).
- stream_pcm(): raw PCM chunks for the agent's LiveKit voice track, as Cartesia generates them
  (SSE: https://docs.cartesia.ai/api-reference/tts/sse), so playback starts on the first chunk.
The transcript is our normalized reply plus Cartesia markup (<spell> for IDs, see
app.agent.normalize.cartesia_transcript); Cartesia's own normalizer stays on ("auto").
"""

import base64
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack

import httpx

from app.core.config import settings
from app.agent.configuration import AgentTuning

CARTESIA_TTS_URL = "https://api.cartesia.ai/tts/bytes"
CARTESIA_SSE_URL = "https://api.cartesia.ai/tts/sse"
OUTPUT_FORMAT = {"container": "mp3", "sample_rate": 44100, "bit_rate": 128000}


class TTSUnavailable(Exception):
    """TTS isn't configured; the browser falls back to its own speech."""


class TTSError(Exception):
    """Cartesia call failed. Message is safe to log (never contains the API key)."""


def synthesize(transcript: str, *, configuration: AgentTuning | None = None) -> tuple[bytes, str]:
    """MP3 for the browser. Returns (audio bytes, content type)."""
    return _post(transcript, OUTPUT_FORMAT, configuration=configuration)


async def stream_pcm(transcript: str, sample_rate: int,
                     client: httpx.AsyncClient | None = None, *,
                     configuration: AgentTuning | None = None) -> AsyncIterator[bytes]:
    """Raw 16-bit little-endian mono PCM, chunk by chunk as Cartesia streams it. Close the iterator
    (contextlib.aclosing) to cancel: that closes the HTTP response, which stops the generation.
    `client` lets a caller reuse one connection pool; default is a client per call."""
    body, headers = _request(transcript, {"container": "raw", "encoding": "pcm_s16le", "sample_rate": sample_rate},
                             configuration=configuration)
    async with AsyncExitStack() as stack:
        if client is None:
            client = await stack.enter_async_context(httpx.AsyncClient())
        try:
            response = await stack.enter_async_context(client.stream(
                "POST", CARTESIA_SSE_URL, json=body, headers=headers, timeout=settings.tts_timeout_seconds))
            if response.status_code != 200:
                raise TTSError(f"Cartesia returned {response.status_code}")  # body could echo the transcript
            async for event in _sse_events(response):
                kind = event.get("type")
                if kind == "chunk":
                    yield base64.b64decode(event.get("data") or "")
                elif kind == "done":
                    return
                elif kind == "error":  # title/code only: the message could echo the transcript
                    raise TTSError(f"Cartesia stream error {event.get('status_code')}: {event.get('title')}")
            raise TTSError("Cartesia stream ended before 'done'")
        except (httpx.HTTPError, ValueError) as e:  # ValueError: bad JSON or base64
            raise TTSError(f"Cartesia stream failed: {type(e).__name__}") from None


async def _sse_events(response: httpx.Response) -> AsyncIterator[dict]:
    """JSON payloads of a text/event-stream: `data:` lines, one event per blank-line-terminated block."""
    data: list[str] = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            yield json.loads("\n".join(data))
            data = []


def _request(transcript: str, output_format: dict, *, configuration: AgentTuning | None = None) -> tuple[dict, dict]:
    """Request body and headers shared by both endpoints. Raises TTSUnavailable without a key."""
    key = settings.cartesia_api_key.get_secret_value().strip() if settings.cartesia_api_key else ""
    if not key:
        raise TTSUnavailable("Text-to-speech isn't configured (CARTESIA_API_KEY).")
    body = {
        "model_id": settings.cartesia_model,
        "transcript": transcript,
        "voice": {"id": configuration.cartesia_voice_id if configuration else settings.cartesia_voice_id},
        "output_format": output_format,
        "language": "en",
        "normalization": "auto",
    }
    return body, {"Authorization": f"Bearer {key}", "Cartesia-Version": settings.cartesia_version}


def _post(transcript: str, output_format: dict, *, configuration: AgentTuning | None = None) -> tuple[bytes, str]:
    body, headers = _request(transcript, output_format, configuration=configuration)
    try:
        response = httpx.post(CARTESIA_TTS_URL, json=body, headers=headers, timeout=settings.tts_timeout_seconds)
    except httpx.HTTPError as e:
        raise TTSError(f"Cartesia request failed: {type(e).__name__}") from None
    if response.status_code != 200:
        raise TTSError(f"Cartesia returned {response.status_code}")  # body could echo the transcript
    return response.content, response.headers.get("content-type", "audio/mpeg")
