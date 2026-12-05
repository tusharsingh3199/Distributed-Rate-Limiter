import hmac
import uuid
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from app.limiter import Decision, Limiter
from app.rules import Rule, RuleStore, hash_key
from app.settings import settings

import time
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from app.metrics import *


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = aioredis.from_url(
        settings.redis_url,
        decode_responses=True,
        max_connections=100,
        socket_timeout=settings.redis_timeout,
        socket_connect_timeout=settings.redis_timeout,
    )
    app.state.redis = client
    app.state.limiter = Limiter(client)
    app.state.rules = RuleStore(client, settings.rules_cache_ttl)
    yield
    await client.aclose()


app = FastAPI(title="Rate Limiter Service", lifespan=lifespan)


async def evaluate(app: FastAPI, identity: str, tier: str) -> Decision:
    tier, rule = await app.state.rules.get_rule(tier)
    limiter: Limiter = app.state.limiter
    # The algorithm is part of the key: switching algorithms must never reuse a
    # key of a different Redis type (that would raise WRONGTYPE).
    key = f"rl:{tier}:{rule.algorithm}:{identity}"
    window_ms = int(rule.window_seconds * 1000)
    try:
        if rule.algorithm == "fixed_window":
            return await limiter.fixed_window(key, rule.limit, window_ms)
        if rule.algorithm == "sliding_window":
            return await limiter.sliding_window(key, rule.limit, window_ms, uuid.uuid4().hex)
        return await limiter.token_bucket(key, rule.limit, rule.refill_per_sec)
    except Exception:
        # Redis down or too slow: apply the fail-open / fail-closed policy.
        return Decision(settings.fail_mode == "open", rule.limit, 0, 1000)


def rate_limit_headers(d: Decision) -> dict[str, str]:
    headers = {"X-RateLimit-Limit": str(d.limit), "X-RateLimit-Remaining": str(d.remaining)}
    if not d.allowed:
        headers["Retry-After"] = str(max(1, -(-d.retry_after_ms // 1000)))  # round UP
    return headers


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    if not request.url.path.startswith("/api/"):
        return await call_next(request)

    tier = None
    api_key = request.headers.get("x-api-key")
    if api_key:
        tier = await request.app.state.rules.tier_for_key(api_key)

    if tier:                                   # registered key: limit per key
        identity = f"key:{hash_key(api_key)}"
    else:                                      # no key / unknown key: limit per IP
        ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
        identity, tier = f"ip:{ip}", "anonymous"

    decision = await evaluate(request.app, identity, tier)
    headers = rate_limit_headers(decision)

    if not decision.allowed:
        return JSONResponse(
            status_code=429,
            content={"error": "rate_limited", "retry_after_ms": decision.retry_after_ms},
            headers=headers,
        )
    response = await call_next(request)
    response.headers.update(headers)
    return response


@app.get("/api/hello")
async def hello():
    return {"message": "hello"}


# ------------------------------------------------------------------ admin
def require_admin(x_admin_token: str = Header(default="")):
    if not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(status_code=401, detail="bad admin token")


@app.put("/admin/rules/{tier}", dependencies=[Depends(require_admin)])
async def put_rule(tier: str, rule: Rule, request: Request):
    await request.app.state.rules.set_rule(tier, rule)
    return {"tier": tier, "rule": rule}


@app.put("/admin/keys", dependencies=[Depends(require_admin)])
async def put_key(api_key: str, tier: str, request: Request):
    await request.app.state.rules.set_key_tier(api_key, tier)
    return {"tier": tier}


@app.get("/health")
async def health(request: Request):
    try:
        await request.app.state.redis.ping()
        return {"status": "ok", "redis": "up"}
    except Exception:
        return JSONResponse(status_code=503, content={"status": "degraded", "redis": "down"})


async def evaluate(app: FastAPI, identity: str, tier: str) -> Decision:
    tier, rule = await app.state.rules.get_rule(tier)
    limiter: Limiter = app.state.limiter
    key = f"rl:{tier}:{rule.algorithm}:{identity}"
    window_ms = int(rule.window_seconds * 1000)

    start = time.perf_counter()
    try:
        if rule.algorithm == "fixed_window":
            decision = await limiter.fixed_window(key, rule.limit, window_ms)
        elif rule.algorithm == "sliding_window":
            decision = await limiter.sliding_window(key, rule.limit, window_ms, uuid.uuid4().hex)
        else:
            decision = await limiter.token_bucket(key, rule.limit, rule.refill_per_sec)
    except Exception:
        REDIS_ERRORS.labels(settings.fail_mode).inc()
        decision = Decision(settings.fail_mode == "open", rule.limit, 0, 1000)
    finally:
        CHECK_LATENCY.labels(rule.algorithm).observe(time.perf_counter() - start)

    REQUESTS.labels(tier, rule.algorithm, "allowed" if decision.allowed else "blocked").inc()
    return decision


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)