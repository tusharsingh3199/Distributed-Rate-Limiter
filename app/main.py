import time
import uuid
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from app.limiter import Decision, Limiter
from app.metrics import CHECK_LATENCY, REDIS_ERRORS, REQUESTS
from app.rules import Rule, RuleStore
from app.settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    client = aioredis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_timeout=settings.redis_timeout,
        socket_connect_timeout=settings.redis_timeout,
    )
    app.state.redis = client
    app.state.limiter = Limiter(client)
    app.state.rules = RuleStore(client, settings.rules_cache_ttl)
    yield
    await client.aclose()


app = FastAPI(title="Rate Limiter Service", lifespan=lifespan)


# ----------------------------------------------------------------- core logic
def client_identity(request: Request, api_key: str | None) -> str:
    """Who is this caller? API key if present, otherwise their IP.

    nginx sets X-Real-IP to the TCP peer address (clients can't forge it because nginx
    overwrites it). The app port is NOT published, so nothing bypasses nginx.
    """
    if api_key:
        return f"key:{api_key}"
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")
    return f"ip:{ip}"


async def evaluate(app: FastAPI, identity: str, tier: str, cost: int = 1) -> tuple[Decision, Rule]:
    """Run the right algorithm for this tier's rule and record metrics."""
    rule = await app.state.rules.get_rule(tier)
    limiter: Limiter = app.state.limiter
    key = f"rl:{tier}:{identity}"
    window_ms = int(rule.window_seconds * 1000)

    start = time.perf_counter()
    try:
        if rule.algorithm == "fixed_window":
            decision = await limiter.fixed_window(key, rule.limit, window_ms, cost)
        elif rule.algorithm == "sliding_window":
            decision = await limiter.sliding_window(key, rule.limit, window_ms, uuid.uuid4().hex)
        else:
            decision = await limiter.token_bucket(key, rule.limit, rule.refill_per_sec, cost)
    except Exception:
        # Redis is down or too slow. Policy decision: fail open or fail closed?
        REDIS_ERRORS.labels(settings.fail_mode).inc()
        allowed = settings.fail_mode == "open"
        decision = Decision(allowed, rule.limit, 0, 1000)
    finally:
        CHECK_LATENCY.labels(rule.algorithm).observe(time.perf_counter() - start)

    REQUESTS.labels(tier, rule.algorithm, "allowed" if decision.allowed else "blocked").inc()
    return decision, rule


def rate_limit_headers(decision: Decision) -> dict[str, str]:
    headers = {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(decision.remaining),
    }
    if not decision.allowed:
        # Retry-After is in whole seconds; round UP so clients don't retry too early.
        headers["Retry-After"] = str(max(1, -(-decision.retry_after_ms // 1000)))
    return headers


# ----------------------------------------------- middleware: protect /api/* routes
@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    if not request.url.path.startswith("/api/"):
        return await call_next(request)

    api_key = request.headers.get("x-api-key")
    identity = client_identity(request, api_key)
    if api_key:
        tier = await request.app.state.rules.tier_for_key(api_key)
    else:
        tier = "anonymous"

    decision, _ = await evaluate(request.app, identity, tier)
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


# ------------------------------------------------------------------ demo endpoint
@app.get("/api/hello")
async def hello():
    return {"message": "hello"}


# ------------------------------- standalone mode: other services ask "may X proceed?"
class CheckRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=200)
    tier: str = "free"
    cost: int = Field(default=1, ge=1, le=1000)


@app.post("/v1/check")
async def check(body: CheckRequest, request: Request):
    decision, _ = await evaluate(request.app, f"id:{body.identifier}", body.tier, body.cost)
    return JSONResponse(
        status_code=200 if decision.allowed else 429,
        content={
            "allowed": decision.allowed,
            "limit": decision.limit,
            "remaining": decision.remaining,
            "retry_after_ms": decision.retry_after_ms,
        },
        headers=rate_limit_headers(decision),
    )


# --------------------------------------------------------------------------- admin
def require_admin(x_admin_token: str = Header(default="")):
    if x_admin_token != settings.admin_token:
        raise HTTPException(status_code=401, detail="bad admin token")


@app.put("/admin/rules/{tier}", dependencies=[Depends(require_admin)])
async def put_rule(tier: str, rule: Rule, request: Request):
    await request.app.state.rules.set_rule(tier, rule)
    return {"tier": tier, "rule": rule}


@app.put("/admin/keys/{api_key}", dependencies=[Depends(require_admin)])
async def put_key(api_key: str, tier: str, request: Request):
    await request.app.state.rules.set_key_tier(api_key, tier)
    return {"api_key": api_key, "tier": tier}


# ------------------------------------------------------------------ ops endpoints
@app.get("/health")
async def health(request: Request):
    try:
        await request.app.state.redis.ping()
        return {"status": "ok", "redis": "up"}
    except Exception:
        # App is alive, Redis is not. Report it, but don't crash the container.
        return JSONResponse(status_code=503, content={"status": "degraded", "redis": "down"})


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
