from prometheus_client import CollectorRegistry

from distributed_rate_limiter import FixedWindow, Limit, RateLimiter
from distributed_rate_limiter.metrics import PrometheusObserver, render


async def test_outcomes_are_counted_with_bounded_labels(redis_client, clock):
    registry = CollectorRegistry()
    limiter = RateLimiter(redis_client, prefix="m", clock_ms=clock, observers=[PrometheusObserver(registry)])
    limit = Limit("m", FixedWindow("1/min"))
    await limiter.check("user-a", limit)
    await limiter.check("user-a", limit)
    text = render(registry)[0].decode()
    assert 'drl_decisions_total{algorithm="fixed_window",limit="m",outcome="allowed"} 1.0' in text
    assert 'drl_decisions_total{algorithm="fixed_window",limit="m",outcome="denied"} 1.0' in text
    assert "user-a" not in text


async def test_fail_open_is_separate_from_allowed(dead_client):
    registry = CollectorRegistry()
    limiter = RateLimiter(dead_client, timeout=0.2, observers=[PrometheusObserver(registry)])
    await limiter.check("u", Limit("m", FixedWindow("1/min")))
    assert 'outcome="fail_open"' in render(registry)[0].decode()
