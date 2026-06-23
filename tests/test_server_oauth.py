from fastapi.testclient import TestClient

import server


def test_oauth_start_unknown_token_returns_400(monkeypatch):
    async def fake_get(token):
        return None

    monkeypatch.setattr(server, "get_oauth_flow", fake_get)
    client = TestClient(server.app)
    resp = client.get("/oauth/start?token=nope")
    assert resp.status_code == 400


def test_oauth_callback_unknown_state_returns_400(monkeypatch):
    async def fake_get(token):
        return None

    monkeypatch.setattr(server, "get_oauth_flow", fake_get)
    client = TestClient(server.app)
    resp = client.get("/oauth/callback?code=x&state=nope")
    assert resp.status_code == 400


def test_oauth_callback_missing_params_returns_400():
    client = TestClient(server.app)
    resp = client.get("/oauth/callback")
    assert resp.status_code == 400
