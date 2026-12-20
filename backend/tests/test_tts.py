"""Cartesia TTS route: speaks only the session's latest reply; clear 503/502 for the browser fallback."""

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.state import Turn
from app.api.routes import chat as chat_routes
from app.api.routes.tts import latest_reply
from app.core.config import settings
from app.main import app
from app.services import tts as tts_service
from tests.helpers import make_session

client = TestClient(app)


def test_latest_reply_is_everything_since_the_last_caller_turn():
    turns = [Turn("supervisor", "Hello."), Turn("caller", "hi"), Turn("scheduling", "Sure."),
             Turn("system", "To confirm, APT-00042.")]
    assert latest_reply(turns) == "Sure. To confirm, APT-00042."
    assert latest_reply(turns[:1]) == "Hello."  # the greeting
    assert latest_reply(turns[:2]) == ""  # caller spoke last: nothing to say yet


@pytest.fixture
def session(db, monkeypatch):
    s, _, _ = make_session(db)
    monkeypatch.setitem(chat_routes._sessions, s.session_id, s)
    return s


@pytest.fixture
def cartesia(monkeypatch):
    calls = []

    def fake_post(url, json, headers, timeout):
        calls.append({"url": url, "json": json, "headers": headers})
        return httpx.Response(200, content=b"ID3fake-mp3", headers={"content-type": "audio/mpeg"})

    monkeypatch.setattr(settings, "cartesia_api_key", SecretStr("sk_car_test"))
    monkeypatch.setattr(tts_service.httpx, "post", fake_post)
    return calls


def test_speaks_latest_reply_with_spell_markup(session, cartesia):
    conversation = session.session.conversation
    conversation.transcript = [*conversation.transcript, Turn("caller", "When is Doctor Chen free?"),
                               Turn("scheduling", "Doctor Chen has 9 AM. Your ID is APT-00042.")]
    res = client.post(f"/chat/sessions/{session.session_id}/tts")
    assert res.status_code == 200 and res.content == b"ID3fake-mp3"
    assert res.headers["content-type"] == "audio/mpeg" and res.headers["cache-control"] == "no-store"
    sent = cartesia[0]
    assert sent["url"] == tts_service.CARTESIA_TTS_URL
    assert sent["json"]["transcript"] == "Doctor Chen has 9 AM. Your ID is <spell>APT 00042</spell>."
    assert sent["json"]["voice"] == {"id": settings.cartesia_voice_id}
    assert sent["headers"]["Authorization"] == "Bearer sk_car_test"
    assert sent["headers"]["Cartesia-Version"] == settings.cartesia_version


def test_unknown_session_404_and_nothing_to_say_409(session, cartesia, db):
    assert client.post("/chat/sessions/nope/tts").status_code == 404
    session.session.conversation.transcript = [*session.session.conversation.transcript, Turn("caller", "hi")]
    assert client.post(f"/chat/sessions/{session.session_id}/tts").status_code == 409


def test_not_configured_is_503_so_browser_speaks(session, monkeypatch):
    monkeypatch.setattr(settings, "cartesia_api_key", SecretStr("  "))
    res = client.post(f"/chat/sessions/{session.session_id}/tts")
    assert res.status_code == 503 and "CARTESIA_API_KEY" in res.json()["detail"]


def test_upstream_failure_is_502_without_leaking_key(session, monkeypatch, caplog):
    monkeypatch.setattr(settings, "cartesia_api_key", SecretStr("sk_car_secret"))
    monkeypatch.setattr(tts_service.httpx, "post",
                        lambda *a, **k: httpx.Response(401, text="invalid api key"))
    res = client.post(f"/chat/sessions/{session.session_id}/tts")
    assert res.status_code == 502 and res.json()["detail"] == "Speech synthesis failed."
    assert "sk_car_secret" not in caplog.text and "sk_car_secret" not in res.text

    def boom(*a, **k):
        raise httpx.ConnectTimeout("timed out")
    monkeypatch.setattr(tts_service.httpx, "post", boom)
    assert client.post(f"/chat/sessions/{session.session_id}/tts").status_code == 502
