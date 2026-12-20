"""Deepgram Flux (listen v2) streaming: 16 kHz linear16 audio in, Partial / Utterance events out."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress

from deepgram import AsyncDeepgramClient

from app.core.config import settings
from app.agent.configuration import AgentTuning
from app.voice.turns import Partial, TurnAggregator, Utterance

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000  # Flux's recommended rate for raw audio
FRAME_MS = 80  # Flux's recommended chunk: 2560 bytes of 16 kHz mono linear16
CLOSE_TIMEOUT_SECONDS = 5  # wait for the last transcripts after CloseStream

OnEvent = Callable[[Partial | Utterance], Awaitable[None]]


async def transcribe(audio: AsyncIterator[bytes], on_event: OnEvent, *, configuration: AgentTuning | None = None) -> bool:
    """Stream audio over one Flux socket. Returns True when the audio ended (stream closed
    cleanly), False when Deepgram closed first (the caller reconnects). Connect errors raise."""
    assert settings.deepgram_api_key  # checked by the voice route before anything starts
    client = AsyncDeepgramClient(api_key=settings.deepgram_api_key.get_secret_value())
    tuning = configuration or settings
    async with client.listen.v2.connect(
        model=settings.deepgram_model,
        encoding="linear16",
        sample_rate=SAMPLE_RATE,
        eot_threshold=tuning.deepgram_eot_threshold,  # None: Deepgram default (omitted)
        eot_timeout_ms=tuning.deepgram_eot_timeout_ms,
    ) as socket:
        reader = asyncio.create_task(_read(socket, on_event))
        try:
            async for chunk in audio:
                if reader.done():
                    return False
                await socket.send_media(chunk)
            await socket.send_close_stream()
            with suppress(TimeoutError):
                await asyncio.wait_for(reader, CLOSE_TIMEOUT_SECONDS)
            return True
        finally:
            reader.cancel()


async def _read(socket, on_event: OnEvent) -> None:
    turns = TurnAggregator()
    try:
        async for message in socket:
            kind = getattr(message, "type", None)
            if kind == "TurnInfo":
                if event := turns.feed(message.event, message.turn_index, message.transcript):
                    await on_event(event)
            elif kind in ("Error", "ConfigureFailure", "Warning"):
                logger.warning("Deepgram stream event: %s", kind)
    except Exception as e:  # socket dropped; transcribe() sees the reader finish and reconnects
        logger.warning("Deepgram socket closed: %s", type(e).__name__)
