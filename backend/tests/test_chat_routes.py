from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)  # no lifespan: no DB or LLM calls needed here


def test_start_session_returns_greeting():
    body = client.post("/chat/sessions").json()
    assert body["session_id"] and "How can I help" in body["reply"]


def test_unknown_session_404_and_validation_422():
    assert client.post("/chat/sessions/nope/messages", json={"message": "hi"}).status_code == 404
    sid = client.post("/chat/sessions").json()["session_id"]
    assert client.post(f"/chat/sessions/{sid}/messages", json={"message": ""}).status_code == 422
    assert client.post(f"/chat/sessions/{sid}/messages", json={"message": "hello\x00there"}).status_code == 422


def test_message_round_trip_returns_typed_state(db, monkeypatch):
    """Regression: intents became a list and every /messages call returned 500."""
    from app.api.routes import chat as chat_routes
    from tests.helpers import make_session, response, text, triaged

    session, _, _ = make_session(db, [response(text("We have two dermatologists."))],
                                 [triaged(intents=["greeting", "discover_doctors"], first_name="Maria",
                                          last_name="Gonzalez")])
    monkeypatch.setitem(chat_routes._sessions, session.session_id, session)
    res = client.post(f"/chat/sessions/{session.session_id}/messages",
                      json={"message": "Hi, Maria Gonzalez here. Which dermatologists do you have?"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["intents"] == ["greeting", "discover_doctors"]
    assert body["caller_details"]["intents"] == "greeting, discover_doctors"
    assert "identity" not in body and body["verified"] is False  # whether a name is on file isn't exposed
    assert body["active_agent"] == "scheduling" and body["pending_action"] is None
