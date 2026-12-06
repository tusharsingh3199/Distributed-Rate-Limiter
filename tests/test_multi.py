import asyncio

import pytest

from distributed_rate_limiter import GCRA, ConfigError, FixedWindow, Limit, SlidingWindowCounter


async def test_denial_consumes_nothing(limiter):
    strict, loose = Limit("strict", FixedWindow("2/min")), Limit("loose", FixedWindow("5/min"))
    out = [await limiter.check_many([("user", strict), ("global", loose)]) for _ in range(4)]
    assert [d.allowed for d in out] == [True, True, False, False]
    assert out[2].limit_name == "strict"
    assert (await limiter.check("global", loose)).remaining == 2


async def test_allowed_decision_reports_tightest_limit(limiter):
    tight, wide = Limit("tight", FixedWindow("3/min")), Limit("wide", FixedWindow("100/min"))
    d = await limiter.check_many([("a", wide), ("a", tight)])
    assert (d.limit_name, d.remaining) == ("tight", 2)


async def test_binding_limit_has_longest_wait(limiter):
    short, long = Limit("short", FixedWindow("1/s")), Limit("long", FixedWindow("1/min"))
    await limiter.check_many([("a", short), ("a", long)])
    denied = await limiter.check_many([("a", short), ("a", long)])
    assert (denied.limit_name, denied.retry_after_ms) == ("long", 60_000)


async def test_mixed_algorithms_are_atomic(limiter):
    burst, quota = Limit("g", GCRA("60/min", burst=2)), Limit("f", FixedWindow("10/min"))
    results = [await limiter.check_many([("u", burst), ("u", quota)]) for _ in range(3)]
    assert [d.allowed for d in results] == [True, True, False]
    assert (await limiter.check("u", quota)).remaining == 7


async def test_duplicate_or_empty_checks_are_rejected(limiter):
    limit = Limit("dup", FixedWindow("5/min"))
    for checks in ([("a", limit), ("a", limit)], []):
        with pytest.raises(ConfigError):
            await limiter.check_many(checks)


@pytest.mark.parametrize("algorithm", [FixedWindow, SlidingWindowCounter, GCRA])
async def test_concurrent_requests_never_exceed_limit(live_limiter, algorithm):
    limit = Limit("race", algorithm("50/h"))
    decisions = await asyncio.gather(*(live_limiter.check("u", limit) for _ in range(200)))
    assert {d.source for d in decisions} == {"redis"}
    assert sum(d.allowed for d in decisions) == 50


async def test_concurrent_multi_limit_is_all_or_nothing(live_limiter):
    per_user, shared = Limit("user", FixedWindow("50/h")), Limit("shared", FixedWindow("100/h"))
    decisions = await asyncio.gather(*(live_limiter.check_many([("u", per_user), ("g", shared)]) for _ in range(200)))
    assert {d.source for d in decisions} == {"redis"}
    assert sum(d.allowed for d in decisions) == 50
    assert (await live_limiter.check("g", shared)).remaining == 49