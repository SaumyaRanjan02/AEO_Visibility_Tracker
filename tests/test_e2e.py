from pathlib import Path

from tests.conftest import register


def _setup(c):
    register(c)
    csv = (Path(__file__).parent.parent / "samples" / "prompts_dhampur_green.csv").read_text()
    r = c.post("/api/prompts/import", json={"csv": csv}).json()
    assert r["added"] == 40 and not r["errors"]
    assert c.put("/api/keys/mock", json={"api_key": "mock-key-1234"}).json()["status"] == "valid"
    s = c.get("/api/settings").json()
    s.update(brand_domain="dhampurgreen.com", brand_aliases=["Dhampur", "DG"],
             competitors=["Two Brothers", "Organic Tattva"],
             platforms=[{"provider": "mock", "model": "mock-1"}], reader_provider="mock", reader_model="mock-1",
             samples_per_prompt=2)
    assert c.put("/api/settings", json=s).status_code == 200


def test_full_run(client):
    from app.services.runner import execute_run
    _setup(client)
    run = client.post("/api/runs", json={}).json()
    assert run["planned_calls"] == 80
    assert client.post("/api/runs", json={}).status_code == 409  # one active run at a time
    execute_run(run["id"])
    r = client.get("/api/runs/%d" % run["id"]).json()
    assert r["status"] == "completed", r
    ms = {m["platform"]: m for m in client.get("/api/metrics").json()}
    assert ms["all"]["answers"] == 80 and 0 < ms["all"]["mention_rate"] < 100
    assert client.get("/api/metrics/top-citations").json()["items"][0]["domain"] == "amazon.in"
    assert client.get("/api/export/metrics.csv").text.startswith("run_label,platform")
    # re-running the same run is idempotent (resume path)
    execute_run(run["id"])
    assert client.get("/api/metrics").json()[0]["answers"] == 80


def test_run_blocked_without_config(client):
    register(client)
    r = client.post("/api/runs", json={})
    assert r.status_code == 422 and "prompts" in r.json()["detail"]


def test_budget_cap(client):
    _setup(client)
    s = client.get("/api/settings").json()
    s["max_calls_per_run"] = 10
    client.put("/api/settings", json=s)
    assert "exceeds" in client.post("/api/runs", json={}).json()["detail"]


def test_auth_failure_aborts_platform(client, monkeypatch):
    from app.providers.base import ProviderError
    from app.providers.mock import MockProvider
    from app.services.runner import execute_run
    _setup(client)
    calls = {"n": 0}

    def bad(self, *a):
        calls["n"] += 1
        raise ProviderError("mock returned 401: bad key", auth=True)
    monkeypatch.setattr(MockProvider, "ask", bad)
    run = client.post("/api/runs", json={}).json()
    execute_run(run["id"])
    r = client.get("/api/runs/%d" % run["id"]).json()
    assert r["status"] == "failed" and "401" in r["error"]
    assert calls["n"] < 80  # stopped hammering after the auth error


def test_bad_model_aborts_fast(client, monkeypatch):
    from app.providers.base import ProviderError
    from app.providers.mock import MockProvider
    from app.services.runner import execute_run
    _setup(client)
    calls = {"n": 0}

    def gone(self, *a):
        calls["n"] += 1
        raise ProviderError("mock returned 404: model retired (check the model name in Settings)", fatal=True)
    monkeypatch.setattr(MockProvider, "ask", gone)
    run = client.post("/api/runs", json={}).json()
    execute_run(run["id"])
    r = client.get("/api/runs/%d" % run["id"]).json()
    assert r["status"] == "failed" and "model name" in r["error"]
    assert r["done_calls"] == 80 and calls["n"] <= 4  # at most one in-flight call per worker
    models = client.get("/api/keys/mock/models").json()
    assert models["live"] and models["models"] == ["mock-1"]


def test_quota_exhaustion_stops_early(client, monkeypatch):
    from app.providers.base import ProviderError
    from app.providers.mock import MockProvider
    from app.services.runner import execute_run
    _setup(client)
    calls = {"n": 0}

    def broke(self, *a):
        calls["n"] += 1
        raise ProviderError("mock returned 429: You exceeded your current quota (check plan/billing for this key)",
                            retryable=True, quota=True)
    monkeypatch.setattr(MockProvider, "ask", broke)
    run = client.post("/api/runs", json={}).json()
    execute_run(run["id"])
    r = client.get("/api/runs/%d" % run["id"]).json()
    assert r["status"] == "failed" and "billing" in r["error"]
    # each slot retries 3x; stop after ~3 slots (+ in-flight workers) instead of all 80
    assert calls["n"] <= 4 * (3 + 4)
