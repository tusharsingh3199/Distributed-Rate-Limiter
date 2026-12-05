import asyncio
import uuid


async def test_fixed_window_allows_limit_then_blocks(limiter):
    results = [await limiter.fixed_window("fw:a", 3, 60_000) for _ in range(5)]
    assert [r.allowed for r in results] == [True, True, True, False, False]
    assert results[0].remaining == 2
    assert results[3].retry_after_ms > 0


async def test_fixed_window_resets_after_window(limiter):
    for _ in range(3):
        await limiter.fixed_window("fw:b", 2, 300)
    await asyncio.sleep(0.4)
    assert (await limiter.fixed_window("fw:b", 2, 300)).allowed


async def test_concurrent_requests_never_exceed_limit(limiter):
    results = await asyncio.gather(*(limiter.fixed_window("c", 50, 60_000) for _ in range(200)))
    assert sum(r.allowed for r in results) == 50


async def test_sliding_window_blocks_then_recovers(limiter):
    async def hit():
        return await limiter.sliding_window("sw:a", 3, 600, uuid.uuid4().hex)

    assert all([(await hit()).allowed for _ in range(3)])
    blocked = await hit()
    assert not blocked.allowed and 0 < blocked.retry_after_ms <= 600
    await asyncio.sleep(0.7)
    assert (await hit()).allowed


async def test_token_bucket_burst_then_refill(limiter):
    first = [await limiter.token_bucket("tb:a", 5, 2) for _ in range(6)]
    assert [r.allowed for r in first] == [True] * 5 + [False]
    await asyncio.sleep(1.0)             # 2 tokens/sec -> about 2 tokens come back
    again = [await limiter.token_bucket("tb:a", 5, 2) for _ in range(3)]
    assert [r.allowed for r in again] == [True, True, False]

async def test_token_bucket_never_exceeds_capacity(limiter):
    await limiter.token_bucket("tb:b", 3, 1000)
    await asyncio.sleep(0.2)             # uncapped would be about 200 tokens
    d = await limiter.token_bucket("tb:b", 3, 1000)
    assert d.remaining <= 2              # capacity 3 minus the 1 just spent


async def test_every_key_gets_a_ttl(limiter, redis_client):
    await limiter.fixed_window("ttl:f", 5, 5000)
    await limiter.sliding_window("ttl:s", 5, 5000, "x")
    await limiter.token_bucket("ttl:t", 5, 1)
    for key in ("ttl:f", "ttl:s", "ttl:t"):
        assert await redis_client.pttl(key) > 0