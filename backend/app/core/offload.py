"""Keep synchronous work alive and join it before cancellation releases shared resources."""
import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar('T')


async def run_sync(function: Callable[..., T], *args, **kwargs) -> T:
    """A cancelled await cannot stop a running thread. Drain it before propagating cancellation.

    Voice and phone shutdown must not release runtime ownership or close the EHR while a model
    tool or transcript write can still finish. A stuck operation keeps shutdown pending; an OS
    kill then leaves the durable claim for explicit recovery instead of allowing an overlap.
    """
    return await finish_on_cancel(asyncio.to_thread(function, *args, **kwargs))


async def finish_on_cancel(operation: Awaitable[T]) -> T:
    """Finish owned work before propagating cancellation, including repeated shutdown cancels."""
    task = asyncio.ensure_future(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue  # a second stop request must not abandon owned work
            except Exception:
                break
        if not task.cancelled():
            task.exception()  # consume worker failures without replacing the original cancellation
        raise
