"""Tests for the three algorithms against a REAL Redis (Lua can't be faked reliably)."""
import asyncio
import uuid

import pytest


# ------------------------------------------------------------------ fixed window
async def test_fixed_window_allows_limit_then_blocks(limiter):
    results = [await limiter.fixed_window("fw:a", limit=3, window_ms=60_000) for _ in range(5)]
    assert [r.allowed for r in results] == [True, True, True, False, False]
    assert results[0].remaining == 2
    assert results[3].retry_after_ms > 0


async def test_fixed_window_resets_after_window(limiter):
    for _ in range(2):
        await limiter.fixed_window("fw:b", limit=2, window_ms=300)
    assert not (await limiter.fixed_window("fw:b", limit=2, window_ms=300)).allowed
    await asyncio.sleep(0.4)
    assert (await limiter.fixed_window("fw:b", limit=2, window_ms=300)).allowed


async def test_fixed_window_cost(limiter):
    assert (await limiter.fixed_window("fw:c", limit=10, window_ms=60_000, cost=7)).allowed
    assert not (await limiter.fixed_window("fw:c", limit=10, window_ms=60_000, cost=7)).allowed


# ---------------------------------------------------------------- sliding window
async def test_sliding_window_blocks_then_frees_slots_gradually(limiter):
    async def hit():
        return await limiter.sliding_window("sw:a", 3, 600, uuid.uuid4().hex)

    assert all([(await hit()).allowed for _ in range(3)])
    blocked = await hit()
    assert not blocked.allowed and 0 < blocked.retry_after_ms <= 600
    await asyncio.sleep(0.7)  # whole window has slid past the first three
    assert (await hit()).allowed


async def test_sliding_window_has_no_boundary_burst(limiter):
    """Requests at the end of one window must still count in the next 'moment'."""

    async def hit():
        return await limiter.sliding_window("sw:b", 3, 1000, uuid.uuid4().hex)

    await asyncio.sleep(0.0)
    for _ in range(3):
        assert (await hit()).allowed
    await asyncio.sleep(0.5)  # halfway through the window: a fixed window might have reset
    assert not (await hit()).allowed


# ------------------------------------------------------------------ token bucket
async def test_token_bucket_burst_then_refill(limiter):
    first = [await limiter.token_bucket("tb:a", capacity=5, refill_per_sec=10) for _ in range(6)]
    assert [r.allowed for r in first] == [True] * 5 + [False]
    assert first[-1].retry_after_ms > 0
    await asyncio.sleep(0.25)  # ~2.5 tokens refilled
    again = [await limiter.token_bucket("tb:a", capacity=5, refill_per_sec=10) for _ in range(3)]
    assert [r.allowed for r in again] == [True, True, False]


async def test_token_bucket_never_exceeds_capacity(limiter):
    await limiter.token_bucket("tb:b", capacity=3, refill_per_sec=1000)
    await asyncio.sleep(0.2)  # would be 200 tokens if uncapped
    results = [await limiter.token_bucket("tb:b", capacity=3, refill_per_sec=1000) for _ in range(4)]
    assert sum(r.allowed for r in results) in (3, 4)  # 3 stored (+ at most 1 refilled mid-loop)


async def test_token_bucket_cost_larger_than_remaining_is_blocked(limiter):
    assert (await limiter.token_bucket("tb:c", 10, 1, cost=8)).allowed
    assert not (await limiter.token_bucket("tb:c", 10, 1, cost=8)).allowed


# --------------------------------------------------- the important one: atomicity
@pytest.mark.parametrize("algo", ["fixed", "sliding", "bucket"])
async def test_concurrent_requests_never_exceed_limit(limiter, algo):
    """200 simultaneous requests, limit 50 -> exactly 50 allowed. This is why we use Lua."""

    async def one():
        if algo == "fixed":
            return await limiter.fixed_window("c:fixed", 50, 60_000)
        if algo == "sliding":
            return await limiter.sliding_window("c:sliding", 50, 60_000, uuid.uuid4().hex)
        return await limiter.token_bucket("c:bucket", 50, refill_per_sec=0.001)

    results = await asyncio.gather(*(one() for _ in range(200)))
    assert sum(r.allowed for r in results) == 50


async def test_idle_keys_get_a_ttl(limiter, redis_client):
    """Every key must expire, otherwise Redis memory grows forever."""
    await limiter.fixed_window("ttl:f", 5, 5000)
    await limiter.sliding_window("ttl:s", 5, 5000, "x")
    await limiter.token_bucket("ttl:t", 5, 1)
    for key in ("ttl:f", "ttl:s", "ttl:t"):
        assert await redis_client.pttl(key) > 0
