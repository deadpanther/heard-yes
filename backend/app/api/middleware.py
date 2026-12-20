"""ASGI middleware: request ids, the request log, security headers and a request body limit."""

import logging
import time
import uuid

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging_config import request_id, valid_request_id

logger = logging.getLogger("app.request")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class RequestContext:
    """Sets the request id (inbound X-Request-ID if well-formed, else a new one), echoes it,
    adds security headers (no-store on /chat and /staff: patient data) and logs
    one line per request with the route template, never the raw path or the client's IP."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        inbound = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"x-request-id"), None)
        rid = valid_request_id(inbound) or uuid.uuid4().hex
        token = request_id.set(rid)
        started, status, responded = time.perf_counter(), 500, False

        async def send_with_headers(message: Message) -> None:
            nonlocal status, responded
            if message["type"] == "http.response.start":
                status, responded = message["status"], True
                headers = MutableHeaders(scope=message)
                for key, value in {**SECURITY_HEADERS, "X-Request-ID": rid}.items():
                    headers[key] = value
                if scope["path"].startswith(("/chat", "/staff")):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            # Unhandled errors: logged here, while the request id is still set, and answered with a
            # plain 500 that still carries the request id and security headers. No detail is sent:
            # it could hold patient data.
            logger.exception("Unhandled error")
            if responded:
                raise
            await JSONResponse({"detail": "Internal server error."}, status_code=500)(
                scope, receive, send_with_headers)
        finally:
            route = scope.get("route")
            logger.info("%s %s %s", scope["method"], getattr(route, "path", "-"), status, extra={
                "method": scope["method"], "route": getattr(route, "path", None), "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1)})
            request_id.reset(token)


class BodySizeLimit:
    """413 for request bodies over max_bytes: by Content-Length up front, and by counting the
    bytes actually received (chunked bodies have no Content-Length)."""

    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        detail = f"Request body too large (limit {self.max_bytes} bytes)."
        declared = next((v for k, v in scope["headers"] if k == b"content-length"), b"0")
        if int(declared) > self.max_bytes:  # the server already rejected a malformed length
            return await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_bytes:
                raise HTTPException(status_code=413, detail=detail)  # FastAPI renders it as JSON
            return message

        await self.app(scope, counted, send)
