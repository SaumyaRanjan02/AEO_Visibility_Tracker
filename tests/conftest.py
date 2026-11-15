import base64
import os

import pytest

os.environ.update({
    "AEO_ENV": "test", "AEO_RUN_WORKER": "false", "AEO_MOCK_PROVIDERS": "true",
    "AEO_ENCRYPTION_KEYS": "v1:" + base64.urlsafe_b64encode(b"k" * 32).decode(),
    "AEO_CALL_DELAY_S": "0", "AEO_RETRY_BACKOFF_S": "0",
})


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AEO_DATABASE_URL", "sqlite:///%s" % (tmp_path / "t.db"))
    from app.config import get_settings
    from app.db import reset_engine
    from app.security.auth import limiter
    get_settings.cache_clear()
    reset_engine()
    limiter.reset()
    from fastapi.testclient import TestClient
    from app.main import create_app
    with TestClient(create_app()) as c:
        yield c
    reset_engine()


def register(c, email="owner@a.com", brand="Dhampur Green"):
    r = c.post("/api/auth/register", json={"email": email, "password": "Str0ngPassw0rd",
                                           "company_name": "Co " + email, "brand_name": brand})
    assert r.status_code == 201, r.text
    c.headers["x-csrf-token"] = c.cookies.get("aeo_csrf")
    return r
