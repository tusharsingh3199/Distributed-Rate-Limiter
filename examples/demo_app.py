import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response

from distributed_rate_limiter.config import create_limiter, load_config
from distributed_rate_limiter.metrics import PrometheusObserver, render
from distributed_rate_limiter.web import RateLimitMiddleware

config = load_config(os.environ.get("DRL_CONFIG", "examples/rules.yaml"))
limiter = create_limiter(config, [PrometheusObserver()])


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await limiter.aclose()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(RateLimitMiddleware, limiter=limiter, rules=config.rules)


@app.get("/api/items")
async def items() -> dict[str, list[int]]:
    return {"items": [1, 2, 3]}


@app.post("/login")
async def login() -> dict[str, bool]:
    return {"ok": True}


@app.get("/livez")
async def livez() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
async def metrics() -> Response:
    body, content_type = render()
    return Response(body, media_type=content_type)
