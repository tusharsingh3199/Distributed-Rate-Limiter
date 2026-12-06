import httpx
import pytest_asyncio

from distributed_rate_limiter.server import ServerSettings, create_app

CONFIG = """
redis:
  url: ${DRL_TEST_REDIS_URL:-redis://localhost:6379/15}
prefix: servertest
limits:
  small: {algorithm: fixed_window, rate: 2/h}
rules: []
"""
TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BODY = {"checks": [{"limit": "small", "key": "user-1"}]}


@pytest_asyncio.fixture
async def server(tmp_path, redis_client):
    path = tmp_path / "rules.yaml"
    path.write_text(CONFIG)
    app = create_app(ServerSettings(str(path), (TOKEN,), metrics=True))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client


async def test_requires_token(server):
    assert (await server.post("/v1/check", json=BODY)).status_code == 401
    bad = {"Authorization": "Bearer wrong-token-wrong-token"}
    assert (await server.post("/v1/check", json=BODY, headers=bad)).status_code == 401


async def test_check_allows_then_denies(server):
    results = [(await server.post("/v1/check", json=BODY, headers=AUTH)).json() for _ in range(3)]
    assert [r["allowed"] for r in results] == [True, True, False]
    assert results[2]["retry_after_ms"] > 0 and results[0]["source"] == "redis"


async def test_unknown_limit_is_rejected(server):
    body = {"checks": [{"limit": "ghost", "key": "u"}]}
    assert (await server.post("/v1/check", json=body, headers=AUTH)).status_code == 422


async def test_probes_and_metrics(server):
    await server.post("/v1/check", json=BODY, headers=AUTH)
    assert [(await server.get(p)).status_code for p in ("/livez", "/readyz")] == [200, 200]
    assert "drl_decisions_total" in (await server.get("/metrics")).text
