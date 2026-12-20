"""stream_pcm: Cartesia SSE -> raw PCM chunks; every failure is a TTSError that never holds the key."""

import asyncio
import base64
import json

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.services import tts
from app.services.tts import TTSError, TTSUnavailable, stream_pcm

KEY = "sk_car_secret"


def sse(*events: dict) -> bytes:
    return b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events)


def chunk(audio: bytes) -> dict:
    return {"type": "chunk", "done": False, "status_code": 206, "data": base64.b64encode(audio).decode()}


DONE = {"type": "done", "done": True, "status_code": 200}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(settings, "cartesia_api_key", SecretStr(KEY))


def collect(response: httpx.Response, seen: list | None = None) -> bytes:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return response

    async def main():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return b"".join([c async for c in stream_pcm("Your ID is <spell>APT 00042</spell>.", 24000, client)])

    return asyncio.run(main())


def test_chunks_until_done_with_request_shape():
    seen = []
    body = sse(chunk(b"\x01\x00" * 3), {"type": "timestamps", "done": False}, chunk(b"\x02\x00"), DONE,
               chunk(b"ignored after done"))
    assert collect(httpx.Response(200, content=body), seen) == b"\x01\x00" * 3 + b"\x02\x00"
    request = seen[0]
    sent = json.loads(request.content)
    assert str(request.url) == tts.CARTESIA_SSE_URL
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert request.headers["Cartesia-Version"] == settings.cartesia_version
    assert sent["transcript"] == "Your ID is <spell>APT 00042</spell>." and sent["normalization"] == "auto"
    assert sent["output_format"] == {"container": "raw", "encoding": "pcm_s16le", "sample_rate": 24000}


@pytest.mark.parametrize("response,expected", [
    (httpx.Response(401, text="invalid api key"), "Cartesia returned 401"),
    (httpx.Response(200, content=sse({"type": "error", "status_code": 500, "title": "Internal error",
                                      "message": "could echo the transcript"})), "500: Internal error"),
    (httpx.Response(200, content=sse(chunk(b"\x01\x00"))), "ended before 'done'"),  # cut off
    (httpx.Response(200, content=b"data: {not json\n\n"), "JSONDecodeError"),
])
def test_failures_are_tts_errors_without_the_key(response, expected):
    with pytest.raises(TTSError) as e:
        collect(response)
    assert expected in str(e.value) and KEY not in str(e.value)
    assert "echo the transcript" not in str(e.value)


def test_network_error_is_a_tts_error():
    def boom(request):
        raise httpx.ConnectTimeout("timed out")

    async def main():
        async with httpx.AsyncClient(transport=httpx.MockTransport(boom)) as client:
            return [c async for c in stream_pcm("Hi.", 24000, client)]

    with pytest.raises(TTSError, match="ConnectTimeout"):
        asyncio.run(main())


def test_not_configured_is_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "cartesia_api_key", SecretStr("  "))
    with pytest.raises(TTSUnavailable):
        collect(httpx.Response(200, content=sse(DONE)))
