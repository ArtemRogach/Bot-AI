from fastapi.testclient import TestClient
import bot.api as api


def test_health_and_signals(monkeypatch):
    monkeypatch.setattr(api, "API_TOKEN", "")
    client = TestClient(api.app)
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["schema_version"] == 1
    r = client.get("/api/signals", params={"limit": 5})
    assert r.status_code == 200 and "items" in r.json()


def test_auth(monkeypatch):
    monkeypatch.setattr(api, "API_TOKEN", "secret")
    client = TestClient(api.app)
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"Authorization": "Bearer secret"}).status_code == 200