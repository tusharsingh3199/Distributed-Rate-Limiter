import os

import pytest
import pytest_asyncio
from redis.asyncio import Redis

from distributed_rate_limiter import RateLimiter

URL = os.environ.get("DRL_TEST_REDIS_URL", "redis://localhost:6379/15")


class FakeClock:
    def __init__(self, now: int = 1_699_999_980_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now

    def advance(self, ms: int) -> None:
        self.now += ms


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest_asyncio.fixture
async def redis_client():
    client = Redis.from_url(URL, max_connections=250)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest_asyncio.fixture
async def limiter(redis_client, clock):
    return RateLimiter(redis_client, prefix="t", clock_ms=clock)


@pytest_asyncio.fixture
async def live_limiter(redis_client):
    return RateLimiter(redis_client, prefix="t", timeout=5.0, on_error="deny")


@pytest_asyncio.fixture
async def dead_client():
    client = Redis.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.05)
    yield client
    await client.aclose()