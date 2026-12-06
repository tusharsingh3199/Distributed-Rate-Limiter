import httpx
from fastapi import Depends, FastAPI

from distributed_rate_limiter import FixedWindow, Limit
from distributed_rate_limiter.fastapi_ext import RateLimit, attach


async def test_dependency_limits_route(live_limiter):
    app = FastAPI()
    attach(app, live_limiter)

    @app.get("/items", dependencies=[Depends(RateLimit(("ip", Limit("route", FixedWindow("2/h")))))])
    async def items() -> dict[str, bool]:
        return {"ok": True}

    transport = httpx.ASGITransport(app=app, client=("1.2.3.4", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = [await client.get("/items") for _ in range(3)]
    assert [r.status_code for r in responses] == [200, 200, 429]
    assert responses[0].headers["x-ratelimit-remaining"] == "1" and responses[2].headers["retry-after"]
