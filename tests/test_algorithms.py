import pytest

from distributed_rate_limiter import GCRA, FixedWindow, InvalidCostError, Limit, SlidingWindowCounter

MIN = 60_000


async def test_fixed_window_blocks_then_resets(limiter, clock):
    limit = Limit("fw", FixedWindow("3/min"))
    results = [await limiter.check("u", limit) for _ in range(4)]
    assert [d.allowed for d in results] == [True, True, True, False]
    assert [d.remaining for d in results[:3]] == [2, 1, 0]
    assert results[3].retry_after_ms == MIN
    clock.advance(MIN)
    assert (await limiter.check("u", limit)).allowed


async def test_fixed_window_retry_shrinks_within_window(limiter, clock):
    limit = Limit("fw", FixedWindow("1/min"))
    await limiter.check("u", limit)
    clock.advance(45_000)
    denied = await limiter.check("u", limit)
    assert not denied.allowed and denied.retry_after_ms == 15_000


async def test_sliding_window_counter_weights_previous_window(limiter, clock):
    limit = Limit("sw", SlidingWindowCounter("10/min"))
    assert all([(await limiter.check("u", limit)).allowed for _ in range(10)])
    assert not (await limiter.check("u", limit)).allowed
    clock.advance(MIN)
    assert not (await limiter.check("u", limit)).allowed
    clock.advance(30_000)
    first = await limiter.check("u", limit)
    assert first.allowed and first.remaining == 4
    rest = [(await limiter.check("u", limit)).allowed for _ in range(10)]
    assert 1 + sum(rest) == 5


async def test_gcra_burst_then_steady_rate(limiter, clock):
    limit = Limit("g", GCRA("60/min", burst=5))
    results = [await limiter.check("u", limit) for _ in range(6)]
    assert [d.allowed for d in results] == [True] * 5 + [False]
    assert results[0].remaining == 4 and results[5].retry_after_ms == 1_000
    clock.advance(1_000)
    assert (await limiter.check("u", limit)).allowed
    assert not (await limiter.check("u", limit)).allowed
    clock.advance(3_000)
    assert [(await limiter.check("u", limit)).allowed for _ in range(4)] == [True, True, True, False]


async def test_cost_consumes_multiple_units(limiter):
    limit = Limit("c", FixedWindow("10/min"))
    assert (await limiter.check("u", limit, cost=7)).remaining == 3
    assert not (await limiter.check("u", limit, cost=7)).allowed


@pytest.mark.parametrize("cost", [0, -1, 4])
async def test_invalid_cost_is_rejected(limiter, cost):
    with pytest.raises(InvalidCostError):
        await limiter.check("u", Limit("c", GCRA("10/min", burst=3)), cost=cost)


async def test_switching_algorithm_never_hits_wrong_type(limiter):
    limits = [Limit("same", a) for a in (FixedWindow("5/min"), SlidingWindowCounter("5/min"), GCRA("5/min"))]
    for limit in (*limits, limits[0]):
        assert (await limiter.check("u", limit)).allowed


async def test_every_key_has_a_ttl(limiter, redis_client):
    for name, algorithm in (("a", FixedWindow("5/min")), ("b", SlidingWindowCounter("5/min")), ("c", GCRA("5/min"))):
        await limiter.check("u", Limit(name, algorithm))
    keys = await redis_client.keys("t:*")
    assert len(keys) == 3
    assert all([await redis_client.pttl(k) > 0 for k in keys])
