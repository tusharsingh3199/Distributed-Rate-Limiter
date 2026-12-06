import asyncio

import pytest
from redis import exceptions as rx

from distributed_rate_limiter import CircuitBreaker, FixedWindow, Limit, RateLimiter

LIMIT = Limit("l", FixedWindow("5/min"))


class Ticker:
    now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_fail_open(dead_client):
    d = await RateLimiter(dead_client, on_error="allow", timeout=0.2).check("u", LIMIT)
    assert d.allowed and d.source == "fail_open" and d.degraded


async def test_fail_closed(dead_client):
    assert (await RateLimiter(dead_client, on_error="deny", timeout=0.2).check("u", LIMIT)).unavailable


async def test_per_limit_policy_overrides_default(dead_client):
    strict = Limit("login", FixedWindow("5/min"), on_error="deny")
    d = await RateLimiter(dead_client, on_error="allow", timeout=0.2).check_many([("u", LIMIT), ("u", strict)])
    assert d.unavailable


async def test_timeout_is_treated_as_outage(dead_client):
    limiter = RateLimiter(dead_client, timeout=0.01)

    async def slow(**_):
        await asyncio.sleep(1)

    limiter._script = slow
    assert (await limiter.check("u", LIMIT)).source == "fail_open"


async def test_programming_errors_are_not_swallowed(dead_client):
    limiter = RateLimiter(dead_client)

    async def broken(**_):
        raise rx.ResponseError("WRONGTYPE")

    limiter._script = broken
    with pytest.raises(rx.ResponseError):
        await limiter.check("u", LIMIT)


async def test_breaker_opens_then_recovers(dead_client):
    ticker = Ticker()
    breaker = CircuitBreaker(failure_threshold=2, reset_timeout=5.0, clock=ticker)
    limiter = RateLimiter(dead_client, breaker=breaker, timeout=0.2)
    calls = 0

    async def failing(**_):
        nonlocal calls
        calls += 1
        raise rx.ConnectionError("down")

    async def healthy(**_):
        return [1, 0, 0, 4]

    limiter._script = failing
    for _ in range(3):
        await limiter.check("u", LIMIT)
    assert breaker.state == "open" and calls == 2
    limiter._script, ticker.now = healthy, 5.0
    assert (await limiter.check("u", LIMIT)).source == "redis"
    assert breaker.state == "closed"


async def test_observer_errors_do_not_break_requests(dead_client):
    seen = []

    class Good:
        def record(self, decision, limits, elapsed_s):
            seen.append(decision)

    class Bad:
        def record(self, decision, limits, elapsed_s):
            raise RuntimeError("boom")

    limiter = RateLimiter(dead_client, observers=[Bad(), Good()], timeout=0.2)
    assert (await limiter.check("u", LIMIT)).allowed and len(seen) == 1
