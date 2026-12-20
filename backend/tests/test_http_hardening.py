"""Request size limit, security headers, request ids and the request log, and /ready."""

import json
import logging
import sys

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.logging_config import JsonFormatter, request_id
from app.main import app

client = TestClient(app)


def test_body_over_limit_is_413_by_length_and_when_chunked():
    big = {"message": "x" * (settings.max_request_body_bytes + 1)}
    res = client.post("/chat/sessions/nope/messages", json=big)
    assert res.status_code == 413 and "too large" in res.json()["detail"]
    assert res.headers["X-Request-ID"]  # the outer middleware still ran

    chunks = (b"x" * 8192 for _ in range(settings.max_request_body_bytes // 8192 + 2))  # no Content-Length
    res = client.post("/chat/sessions/nope/messages", content=chunks,
                      headers={"Content-Type": "application/json"})
    assert res.status_code == 413


def test_body_under_limit_passes_through():
    assert client.post("/chat/sessions/nope/messages", json={"message": "hi"}).status_code == 404


def test_security_headers_and_no_store_on_chat():
    res = client.get("/health")
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["Referrer-Policy"] == "no-referrer"
    assert "Cache-Control" not in res.headers
    assert client.post("/chat/sessions").headers["Cache-Control"] == "no-store"
    assert client.post("/chat/sessions/nope/tts").headers["Cache-Control"] == "no-store"  # errors too


def test_request_id_echoed_when_valid_else_generated():
    assert client.get("/health", headers={"X-Request-ID": "abc-123.x_y"}).headers["X-Request-ID"] == "abc-123.x_y"
    for bad in (b"has space", b"x" * 65, b"a\xe9", b"<script>"):
        rid = client.get("/health", headers={"X-Request-ID": bad}).headers["X-Request-ID"]
        assert rid.encode() != bad and len(rid) == 32
    assert client.get("/health").headers["X-Request-ID"] != client.get("/health").headers["X-Request-ID"]


def test_request_log_has_route_template_not_session_id(caplog):
    with caplog.at_level(logging.INFO, logger="app.request"):
        client.post("/chat/sessions/secret-session-id/messages", json={"message": "hi"},
                    headers={"X-Request-ID": "req-1"})
    record = next(r for r in caplog.records if r.name == "app.request")
    assert record.route == "/chat/sessions/{session_id}/messages" and record.status == 404
    line = json.loads(JsonFormatter().format(record))
    assert "secret-session-id" not in json.dumps(line)
    assert line["method"] == "POST" and line["duration_ms"] >= 0


def test_json_formatter_includes_request_id_and_exception():
    token = request_id.set("rid-42")
    try:
        try:
            raise ValueError("boom")
        except ValueError:
            record = logging.getLogger("app.test").makeRecord(
                "app.test", logging.ERROR, __file__, 1, "failed %s", ("x",), exc_info=sys.exc_info())
        line = json.loads(JsonFormatter().format(record))
    finally:
        request_id.reset(token)
    assert line["request_id"] == "rid-42" and line["msg"] == "failed x" and line["level"] == "ERROR"
    assert "ValueError: boom" in line["exc"]


@pytest.fixture
def ready_env(monkeypatch, db):
    monkeypatch.setattr(settings, "database_path", str(db))
    monkeypatch.setattr(settings, "agent_model", "anthropic:claude-opus-5-5")
    for name in ("supervisor_model", "scheduling_model", "triage_model"):
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-not-a-real-key")
    return monkeypatch


def test_ready_ok(ready_env):
    res = client.get("/ready")
    assert res.status_code == 200 and res.json()["status"] == "ok" and res.json()["missing"] == []
    assert set(res.json()["optional_missing"]) == {"voice", "tts"}


def test_ready_503_names_what_is_missing_never_values(ready_env, tmp_path):
    ready_env.setattr(settings, "anthropic_api_key", None)
    ready_env.setattr(settings, "triage_model", "openai:gpt-5-mini")
    ready_env.setattr(settings, "openai_api_key", None)
    ready_env.setattr(settings, "database_path", str(tmp_path / "missing" / "ehr.db"))
    res = client.get("/ready")
    assert res.status_code == 503
    assert res.json()["missing"] == ["DATABASE_PATH (not writable)", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
    assert str(tmp_path) not in res.text
    assert not (tmp_path / "missing").exists()  # the probe never creates a DB


def test_ready_reports_voice_and_tts_without_failing(ready_env):
    ready_env.setattr(settings, "cartesia_api_key", None)
    ready_env.setattr(settings, "deepgram_api_key", None)
    res = client.get("/ready")
    assert res.status_code == 200
    assert res.json()["optional_missing"]["tts"] == ["CARTESIA_API_KEY"]
    assert "DEEPGRAM_API_KEY" in res.json()["optional_missing"]["voice"]


def test_unhandled_error_keeps_request_id_and_headers_and_hides_details(caplog):
    from fastapi import FastAPI

    from app.api.middleware import RequestContext

    boom = FastAPI()
    boom.add_middleware(RequestContext)

    @boom.get("/chat/boom")
    def explode():
        raise RuntimeError("patient Maria Gonzalez 1978-03-14")

    with caplog.at_level(logging.ERROR, logger="app.request"):
        response = TestClient(boom, raise_server_exceptions=False).get("/chat/boom", headers={"X-Request-ID": "r-1"})
    assert response.status_code == 500 and response.json() == {"detail": "Internal server error."}
    assert response.headers["X-Request-ID"] == "r-1" and response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert any(r.getMessage() == "Unhandled error" for r in caplog.records)


def test_api_docs_are_off_unless_debug():
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404
