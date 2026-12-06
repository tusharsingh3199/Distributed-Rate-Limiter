from typing import Any

from fastapi import HTTPException, Request, Response

from distributed_rate_limiter.core import ConfigError
from distributed_rate_limiter.keys import ClientIP, KeyFunc, parse_key_spec
from distributed_rate_limiter.limiter import Limit, RateLimiter
from distributed_rate_limiter.web import header_items


def attach(app: Any, limiter: RateLimiter) -> None:
    app.state.distributed_rate_limiter = limiter


class RateLimit:
    def __init__(
        self, *checks: tuple[str | KeyFunc, Limit], limiter: RateLimiter | None = None, resolver: ClientIP | None = None,
        cost: int = 1, legacy_headers: bool = True, ietf_headers: bool = False,
    ) -> None:
        if not checks:
            raise ConfigError("RateLimit requires at least one check")
        resolve = resolver or ClientIP()
        self._checks = tuple((parse_key_spec(k, resolve) if isinstance(k, str) else k, lim) for k, lim in checks)
        self._limiter, self._cost, self._legacy, self._ietf = limiter, cost, legacy_headers, ietf_headers

    async def __call__(self, request: Request, response: Response) -> None:
        limiter: RateLimiter = self._limiter or request.app.state.distributed_rate_limiter
        resolved = [(v, lim) for fn, lim in self._checks if (v := fn(request.scope)) is not None]
        if not resolved:
            return
        d = await limiter.check_many(resolved, self._cost)
        if d.unavailable:
            raise HTTPException(503, {"error": "rate_limiter_unavailable"}, {"Retry-After": "1"})
        items = header_items(d, legacy=self._legacy, ietf=self._ietf)
        if not d.allowed:
            detail = {"error": "rate_limited", "limit": d.limit_name, "retry_after": d.retry_after_s}
            raise HTTPException(429, detail, dict(items))
        for name, value in items:
            response.headers[name] = value
