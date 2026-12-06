import hmac
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Self

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CollectorRegistry
from pydantic import BaseModel, Field

from distributed_rate_limiter import metrics
from distributed_rate_limiter.config import Config, create_limiter, load_config
from distributed_rate_limiter.core import ConfigError, InvalidCostError
from distributed_rate_limiter.limiter import Observer


@dataclass(frozen=True, slots=True)
class ServerSettings:
    config_path: str
    tokens: tuple[str, ...]
    metrics: bool = False

    @classmethod
    def from_env(cls) -> Self:
        path = os.environ.get("DRL_CONFIG", "")
        tokens = tuple(t.strip() for t in os.environ.get("DRL_TOKENS", "").split(",") if t.strip())
        if not path:
            raise ConfigError("DRL_CONFIG is required")
        if not tokens or any(len(t) < 16 for t in tokens):
            raise ConfigError("DRL_TOKENS must hold at least one token and every token needs 16+ characters")
        return cls(path, tokens, os.environ.get("DRL_METRICS", "0").lower() in {"1", "true", "yes"})


class CheckItem(BaseModel):
    limit: str = Field(min_length=1, max_length=64)
    key: str = Field(min_length=1, max_length=256)


class CheckRequest(BaseModel):
    checks: list[CheckItem] = Field(min_length=1, max_length=16)
    cost: int = Field(default=1, ge=1, le=10_000)


def create_app(settings: ServerSettings | None = None, config: Config | None = None) -> FastAPI:
    settings = settings or ServerSettings.from_env()
    config = config or load_config(settings.config_path)
    registry = CollectorRegistry()
    observers: list[Observer] = [metrics.PrometheusObserver(registry)] if settings.metrics else []

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.limiter = create_limiter(config, observers)
        yield
        await app.state.limiter.aclose()

    app = FastAPI(title="distributed_rate_limiter", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)

    async def authenticate(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
        supplied = creds.credentials.encode() if creds else b""
        if not any([hmac.compare_digest(supplied, t.encode()) for t in settings.tokens]) or creds is None:
            raise HTTPException(401, "invalid or missing token", {"WWW-Authenticate": "Bearer"})

    @app.post("/v1/check", dependencies=[Depends(authenticate)])
    async def check(body: CheckRequest, request: Request) -> JSONResponse:
        pairs = []
        for item in body.checks:
            if item.limit not in config.limits:
                raise HTTPException(422, f"unknown limit {item.limit!r}")
            pairs.append((item.key, config.limits[item.limit]))
        try:
            d = await request.app.state.limiter.check_many(pairs, body.cost)
        except (InvalidCostError, ConfigError) as exc:
            raise HTTPException(422, str(exc)) from exc
        payload = {
            "allowed": d.allowed, "limit_name": d.limit_name, "limit": d.limit, "remaining": d.remaining,
            "retry_after_ms": d.retry_after_ms, "window_ms": d.window_ms, "source": d.source,
        }
        return JSONResponse(payload, status_code=503 if d.unavailable else 200)

    @app.get("/livez")
    async def livez() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request) -> JSONResponse:
        ready = await request.app.state.limiter.ping()
        return JSONResponse({"status": "ready" if ready else "unavailable"}, status_code=200 if ready else 503)

    if settings.metrics:

        @app.get("/metrics", include_in_schema=False)
        async def metrics_endpoint() -> Response:
            body, content_type = metrics.render(registry)
            return Response(body, media_type=content_type)

    return app