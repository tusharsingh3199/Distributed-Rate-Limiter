import httpx

from distributed_rate_limiter import FixedWindow, Limit, RateLimiter
from distributed_rate_limiter.keys import ClientIP, header_key, ip_key
from distributed_rate_limiter.web import Check, RateLimitMiddleware, Rule


async def echo(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"ok"})


def client_for(limiter, rules, peer="1.2.3.4"):
    transport = httpx.ASGITransport(app=RateLimitMiddleware(echo, limiter, rules), client=(peer, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://test")


def ip_rule(rate="2/h", resolver=None, path="/api/*"):
    return Rule("ip-rule", (Check(Limit("ip", FixedWindow(rate)), ip_key(resolver), "ip"),), path)


async def test_blocks_after_limit_with_headers(live_limiter):
    async with client_for(live_limiter, [ip_rule()]) as client:
        first = await client.get("/api/x")
        codes = [first.status_code] + [(await client.get("/api/x")).status_code for _ in range(2)]
        blocked = await client.get("/api/x")
    assert codes == [200, 200, 429]
    assert (first.headers["x-ratelimit-limit"], first.headers["x-ratelimit-remaining"]) == ("2", "1")
    assert blocked.headers["retry-after"] and blocked.headers["x-ratelimit-remaining"] == "0"
    assert blocked.json()["error"] == "rate_limited"


async def test_unmatched_paths_are_untouched(live_limiter):
    async with client_for(live_limiter, [ip_rule()]) as client:
        assert [(await client.get("/public")).status_code for _ in range(5)] == [200] * 5


async def test_clients_are_limited_independently(live_limiter):
    rules = [ip_rule("1/h")]
    async with client_for(live_limiter, rules, "1.1.1.1") as a, client_for(live_limiter, rules, "2.2.2.2") as b:
        assert [(await a.get("/api/x")).status_code for _ in range(2)] == [200, 429]
        assert (await b.get("/api/x")).status_code == 200


async def test_untrusted_peer_cannot_spoof_forwarded_for(live_limiter):
    rules = [ip_rule("1/h", ClientIP(["10.0.0.0/8"]))]
    async with client_for(live_limiter, rules, "8.8.8.8") as client:
        codes = [(await client.get("/api/x", headers={"X-Forwarded-For": ip})).status_code for ip in ("1.1.1.1", "2.2.2.2")]
    assert codes == [200, 429]


async def test_trusted_proxy_forwards_real_client(live_limiter):
    rules = [ip_rule("1/h", ClientIP(["10.0.0.0/8"]))]
    async with client_for(live_limiter, rules, "10.0.0.1") as client:
        codes = [(await client.get("/api/x", headers={"X-Forwarded-For": ip})).status_code for ip in ("1.1.1.1", "2.2.2.2", "1.1.1.1")]
    assert codes == [200, 200, 429]


async def test_required_key_missing_returns_400(live_limiter):
    check = Check(Limit("k", FixedWindow("5/h")), header_key("X-Api-Key"), "header:X-Api-Key", required=True)
    async with client_for(live_limiter, [Rule("keyed", (check,), "/api/*")]) as client:
        assert (await client.get("/api/x")).status_code == 400
        assert (await client.get("/api/x", headers={"X-Api-Key": "abc"})).status_code == 200


async def test_outage_policies(dead_client):
    for policy, status in (("allow", 200), ("deny", 503)):
        async with client_for(RateLimiter(dead_client, on_error=policy, timeout=0.2), [ip_rule()]) as client:
            assert (await client.get("/api/x")).status_code == status
