import pytest
from fastapi.testclient import TestClient

from app.api import rate_limit
from app.api.rate_limit import MAX_KEYS, TokenBuckets
from app.core.config import settings
from app.main import app


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_bucket_allows_burst_then_reports_wait_and_refills():
    clock = FakeClock()
    b = TokenBuckets(clock)
    assert [b.take(["k"], 3) for _ in range(3)] == [0, 0, 0]
    assert b.take(["k"], 3) == pytest.approx(20)  # 3/min: one token per 20 s
    clock.now += 10
    assert b.take(["k"], 3) == pytest.approx(10)
    clock.now += 10
    assert b.take(["k"], 3) == 0  # refilled one token
    clock.now += 3600
    assert [b.take(["k"], 3) for _ in range(4)][-1] > 0  # refills to the burst, not beyond


def test_keys_are_independent_and_all_must_have_a_token():
    clock = FakeClock()
    b = TokenBuckets(clock)
    assert b.take(["ip:a", "session:1"], 1) == 0
    assert b.take(["ip:b", "session:2"], 1) == 0  # other client, other session
    assert b.take(["ip:a", "session:3"], 1) > 0  # same IP
    assert b.take(["ip:c", "session:1"], 1) > 0  # same session from another IP
    assert b.take(["ip:c"], 1) == 0  # the refused request took nothing from ip:c


def test_bucket_store_is_bounded():
    clock = FakeClock()
    b = TokenBuckets(clock)
    for i in range(MAX_KEYS + 5):
        b.take([f"session:{i}"], 10)
    assert len(b._buckets) <= MAX_KEYS
    assert b.take(["session:0"], 1) == 0  # dropped buckets start full: errs towards allowing


@pytest.fixture
def limits(monkeypatch):
    rate_limit.buckets.clear()
    for name in ("messages", "tts", "voice", "sessions"):
        monkeypatch.setattr(settings, f"rate_limit_{name}_per_minute", 2)
    yield
    rate_limit.buckets.clear()


def test_session_creation_429_with_retry_after_and_json_detail(limits):
    client = TestClient(app, client=("10.0.0.1", 1))
    assert [client.post("/chat/sessions").status_code for _ in range(2)] == [200, 200]
    res = client.post("/chat/sessions")
    assert res.status_code == 429
    assert res.headers["Retry-After"] == "30"  # 2/min: one token per 30 s
    assert "Please wait 30 seconds" in res.json()["detail"]
    assert TestClient(app, client=("10.0.0.2", 1)).post("/chat/sessions").status_code == 200  # per IP


@pytest.mark.parametrize("method, route", [("post", "messages"), ("post", "tts"), ("post", "voice")])
def test_session_routes_limited_per_session_and_per_ip(limits, method, route):
    body = {"json": {"message": "hi"}} if route == "messages" else {}
    a, b = TestClient(app, client=("10.0.1.1", 1)), TestClient(app, client=("10.0.1.2", 1))
    url = f"/chat/sessions/s1/{route}"
    # Unknown session: 404 until the budget is spent, so probing ids costs budget too.
    assert [getattr(a, method)(url, **body).status_code for _ in range(2)] == [404, 404]
    assert getattr(b, method)(url, **body).status_code == 429  # same session, other IP
    assert getattr(b, method)(f"/chat/sessions/s2/{route}", **body).status_code == 404
    assert getattr(a, method)(f"/chat/sessions/s3/{route}", **body).status_code == 429  # same IP


def test_zero_disables_and_unlimited_routes(limits, monkeypatch, db):
    monkeypatch.setattr(settings, "rate_limit_sessions_per_minute", 0)
    monkeypatch.setattr(settings, "database_path", str(db))
    client = TestClient(app, client=("10.0.2.1", 1))
    assert {client.post("/chat/sessions").status_code for _ in range(5)} == {200}
    assert {client.get("/ready").status_code for _ in range(5)} <= {200, 503}  # never 429
    assert {client.delete("/chat/sessions/nope/voice").status_code for _ in range(5)} == {404}
