"""JSON logs with a per-request id.

Our `app.*` loggers log at LOG_LEVEL; third-party libraries only at WARNING and above (httpx,
livekit and the LLM SDKs are chatty at INFO). Uvicorn's own server logs go through the same JSON
handler; its access log is replaced by the request log in app.api.middleware, which records the
route template rather than the raw path (the path holds the session id, a bearer token).

PHI rule: nothing a caller said, and no names or dates of birth, at INFO or above.
"""

import json
import logging
import re
import traceback
from pathlib import Path
from contextvars import ContextVar
from datetime import UTC, datetime

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_STD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def valid_request_id(value: str | None) -> str | None:
    """An inbound X-Request-ID we can safely echo and log, else None."""
    return value if value and _VALID_REQUEST_ID.fullmatch(value) else None


class JsonFormatter(logging.Formatter):
    def __init__(self, *, exception_details: bool = True):
        super().__init__()
        self.exception_details = exception_details

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id.get(),
        }
        # Structured fields passed with logger.info(..., extra={...}).
        entry |= {k: v for k, v in vars(record).items() if k not in _STD_ATTRS}
        if record.exc_info:
            if self.exception_details:
                entry["exc"] = self.formatException(record.exc_info)
            else:
                # Provider exceptions can echo caller text, tokens, or request bodies. Keep
                # diagnostic locations without exception values or source lines in production.
                entry["exc"] = {
                    "type": record.exc_info[0].__name__,
                    "frames": [{"file": Path(f.filename).name, "line": f.lineno, "function": f.name}
                               for f in traceback.extract_tb(record.exc_info[2])],
                }
        return json.dumps(entry, default=str)


def configure_logging(level: str = "INFO", *, exception_details: bool = True) -> None:
    """Idempotent: safe under --reload and repeated calls."""
    root = logging.getLogger()
    handler = next((h for h in root.handlers if getattr(h, "_app_json", False)), None)
    if handler is None:
        handler = logging.StreamHandler()
        handler._app_json = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    handler.setFormatter(JsonFormatter(exception_details=exception_details))
    root.setLevel(logging.WARNING)
    logging.getLogger("app").setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error"):  # server start/stop and errors, as JSON
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    access = logging.getLogger("uvicorn.access")  # replaced by our request log
    access.handlers = []
    access.propagate = False
