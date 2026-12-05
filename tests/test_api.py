import pytest
import redis.asyncio as aioredis

from app.limiter import Limiter
from app.main import app
from app.settings import settings

ADMIN = {"X-Admin-Token": "test-token"}


async def test_anonymous_is_limited_with_proper_headers(api):
    # default 'anonymous' rule: 20 requests / 60 s (fixed window)
    codes = [(await api.get("/api/hello", headers={"X-Real-IP": "1.2.3.4"})).status_code
             for _ in range(22)]
    assert codes[:20] == [200] * 20
    assert codes[20:] == [429, 429]

    blocked = await api.get("/api/hello", headers={"X-Real-IP": "1.2.3.4"})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert blocked.headers["X-RateLimit-Remaining"] == "0"
    assert blocked.json()["error"] == "rate_limited"


async def test_different_ips_have_separate_limits(api):
    for _ in range(20):
        await api.get("/api/hello", headers={"X-Real-IP": "9.9.9.9"})
    assert (await api.get("/api/hello", headers={"X-Real-IP": "9.9.9.9"})).status_code == 429
    assert (await api.get("/api/hello", headers={"X-Real-IP": "8.8.8.8"})).status_code == 200


async def test_success_response_carries_remaining_header(api):
    r = await api.get("/api/hello", headers={"X-Real-IP": "5.5.5.5"})
    assert r.status_code == 200
    assert r.headers["X-RateLimit-Limit"] == "20"
    assert r.headers["X-RateLimit-Remaining"] == "19"


async def test_rules_change_at_runtime_without_redeploy(api):
    await api.put("/admin/keys/key-abc", params={"tier": "free"}, headers=ADMIN)
    r = await api.put(
        "/admin/rules/free",
        json={"algorithm": "fixed_window", "limit": 2, "window_seconds": 60},
        headers=ADMIN,
    )
    assert r.status_code == 200
    codes = [(await api.get("/api/hello", headers={"X-API-Key": "key-abc"})).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_admin_requires_token(api):
    r = await api.put("/admin/rules/free", json={"algorithm": "token_bucket"})
    assert r.status_code == 401


async def test_invalid_rule_is_rejected(api):
    r = await api.put("/admin/rules/free", json={"algorithm": "nonsense"}, headers=ADMIN)
    assert r.status_code == 422


async def test_standalone_check_endpoint(api):
    body = {"identifier": "user-1", "tier": "anonymous"}
    for _ in range(20):
        assert (await api.post("/v1/check", json=body)).status_code == 200
    r = await api.post("/v1/check", json=body)
    assert r.status_code == 429 and r.json()["allowed"] is False


@pytest.mark.parametrize("mode,expected", [("open", 200), ("closed", 429)])
async def test_redis_outage_follows_fail_mode(api, monkeypatch, mode, expected):
    """Limiter's Redis is unreachable. 'open' keeps serving traffic, 'closed' blocks it."""
    dead = aioredis.from_url("redis://localhost:1", socket_connect_timeout=0.05, socket_timeout=0.05)
    monkeypatch.setattr(app.state, "limiter", Limiter(dead))
    monkeypatch.setattr(settings, "fail_mode", mode)
    r = await api.get("/api/hello", headers={"X-Real-IP": "7.7.7.7"})
    assert r.status_code == expected
    await dead.aclose()


async def test_health_and_metrics(api):
    assert (await api.get("/health")).json()["redis"] == "up"
    await api.get("/api/hello", headers={"X-Real-IP": "6.6.6.6"})
    text = (await api.get("/metrics")).text
    assert "rl_requests_total" in text and "rl_check_seconds" in text
