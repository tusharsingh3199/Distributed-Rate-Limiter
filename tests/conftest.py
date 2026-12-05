import os

# Must be set BEFORE importing the app: settings are read at import time.
# DB 15 keeps tests away from any real data in DB 0.
os.environ.setdefault("RL_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("RL_ADMIN_TOKEN", "test-token")

import httpx  # noqa: E402
import pytest_asyncio  # noqa: E402
import redis.asyncio as aioredis  # noqa: E402

from app.limiter import Limiter  # noqa: E402
from app.main import app  # noqa: E402
from app.settings import settings  # noqa: E402


@pytest_asyncio.fixture
async def redis_client():
    client = aioredis.from_url(settings.redis_url, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest_asyncio.fixture
async def limiter(redis_client):
    return Limiter(redis_client)


@pytest_asyncio.fixture
async def api(redis_client):
    """HTTP client wired straight to the ASGI app (no network), with lifespan running."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
