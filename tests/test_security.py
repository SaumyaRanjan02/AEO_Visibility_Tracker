import pytest

from app.security.crypto import CryptoError, decrypt_secret, encrypt_secret
from tests.conftest import register


def test_encrypt_roundtrip_and_aad_binding():
    blob = encrypt_secret("sk-secret-123", 1, "openai")
    assert "sk-secret" not in blob
    assert decrypt_secret(blob, 1, "openai") == "sk-secret-123"
    with pytest.raises(CryptoError):
        decrypt_secret(blob, 2, "openai")  # other tenant
    with pytest.raises(CryptoError):
        decrypt_secret(blob, 1, "anthropic")  # other provider


def test_requires_auth(client):
    assert client.get("/api/settings").status_code == 401


def test_csrf_enforced(client):
    register(client)
    del client.headers["x-csrf-token"]
    r = client.post("/api/prompts", json={"code": "A-1", "text": "hello?", "intent": "brand"})
    assert r.status_code == 403


def test_weak_password_rejected(client):
    r = client.post("/api/auth/register", json={"email": "x@a.com", "password": "short",
                                                "company_name": "x", "brand_name": "y"})
    assert r.status_code == 422


def test_login_and_logout_revokes(client):
    register(client)
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": "owner@a.com", "password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "owner@a.com", "password": "Str0ngPassw0rd"}).status_code == 200
    old = client.cookies.get("aeo_session")
    client.headers["x-csrf-token"] = client.cookies.get("aeo_csrf")
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.set("aeo_session", old)
    assert client.get("/api/auth/me").status_code == 401  # old token no longer valid


def test_tenant_isolation(client):
    register(client, "a@a.com")
    pid = client.post("/api/prompts", json={"code": "A-1", "text": "Tenant A question", "intent": "brand"}).json()["id"]
    client.put("/api/keys/mock", json={"api_key": "mock-key-aaaa"})
    client.cookies.clear()
    register(client, "b@b.com", brand="Other")
    assert client.get("/api/prompts").json() == []
    assert client.get("/api/keys").json() == []
    assert client.put("/api/prompts/%d" % pid, json={"code": "X", "text": "hijack", "intent": "brand"}).status_code == 404
    assert client.delete("/api/prompts/%d" % pid).status_code == 404


def test_key_never_returned(client):
    register(client)
    r = client.put("/api/keys/mock", json={"api_key": "mock-super-secret-9999"})
    assert r.status_code == 200 and r.json()["last4"] == "9999"
    assert "secret" not in client.get("/api/keys").text


def test_security_headers(client):
    r = client.get("/login")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"


def test_member_cannot_change_settings(client):
    register(client)
    assert client.post("/api/auth/users", json={"email": "m@a.com", "password": "Str0ngPassw0rd",
                                                "role": "member"}).status_code == 201
    client.cookies.clear()
    client.post("/api/auth/login", json={"email": "m@a.com", "password": "Str0ngPassw0rd"})
    client.headers["x-csrf-token"] = client.cookies.get("aeo_csrf")
    assert client.get("/api/settings").status_code == 200
    assert client.put("/api/keys/mock", json={"api_key": "mock-key-xxxx"}).status_code == 403


def test_config_refuses_missing_or_weak_secrets(monkeypatch):
    import pytest
    from pydantic import ValidationError
    from app.config import Settings
    monkeypatch.delenv("AEO_SECRET_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    monkeypatch.setenv("AEO_SECRET_KEY", "short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    monkeypatch.setenv("AEO_SECRET_KEY", "x" * 40)
    monkeypatch.setenv("AEO_OPENAI_BASE_URL", "http://insecure.example")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_no_hardcoded_secrets_or_endpoints():
    import pathlib, re
    root = pathlib.Path(__file__).parent.parent / "app"
    pat = re.compile(r"https://api\.|googleapis\.com|change-me|sk-[A-Za-z0-9]{20}|AIza[0-9A-Za-z_-]{20}")
    hits = [str(p) for p in root.rglob("*.py") if pat.search(p.read_text())]
    assert hits == []
