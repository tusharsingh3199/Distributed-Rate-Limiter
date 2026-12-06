import fnmatch
import json
from collections.abc import Awaitable, Callable, Iterable, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any

from distributed_rate_limiter.core import Decision, MissingKeyError
from distributed_rate_limiter.keys import KeyFunc
from distributed_rate_limiter.limiter import Limit, RateLimiter

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def header_items(decision: Decision, *, legacy: bool = True, ietf: bool = False) -> list[tuple[str, str]]:
    if decision.degraded:
        return []
    items: list[tuple[str, str]] = []
    if legacy:
        items += [("X-RateLimit-Limit", str(decision.limit)), ("X-RateLimit-Remaining", str(decision.remaining))]
    if not decision.allowed:
        items.append(("Retry-After", str(decision.retry_after_s)))
    if ietf:
        window = max(1, decision.window_ms // 1000)
        reset = decision.retry_after_s if not decision.allowed else window
        name = decision.limit_name
        items += [("RateLimit-Policy", f'"{name}";q={decision.limit};w={window}'), ("RateLimit", f'"{name}";r={decision.remaining};t={reset}')]
    return items


@dataclass(frozen=True, slots=True)
class Check:
    limit: Limit
    key: KeyFunc
    spec: str
    required: bool = False


@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    checks: tuple[Check, ...]
    path: str = "*"
    methods: frozenset[str] | None = None

    def matches(self, scope: Scope) -> bool:
        if self.methods is not None and str(scope.get("method", "")).upper() not in self.methods:
            return False
        return fnmatch.fnmatchcase(str(scope.get("path", "")), self.path)


def resolve_checks(rules: Iterable[Rule], scope: Scope) -> list[tuple[str, Limit]]:
    resolved: list[tuple[str, Limit]] = []
    seen: set[tuple[str, str, str]] = set()
    for rule in filter(lambda r: r.matches(scope), rules):
        for check in rule.checks:
            value = check.key(scope)
            if value is None:
                if check.required:
                    raise MissingKeyError(rule.name, check.spec)
                continue
            marker = (check.limit.name, check.limit.algorithm.name, value)
            if marker not in seen:
                seen.add(marker)
                resolved.append((value, check.limit))
    return resolved


def _encode(items: Sequence[tuple[str, str]]) -> list[tuple[bytes, bytes]]:
    return [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in items]


async def _reply(send: Send, status: int, body: dict[str, Any], items: Sequence[tuple[str, str]]) -> None:
    payload = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode()), *_encode(items)]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


class RateLimitMiddleware:
    def __init__(
        self, app: ASGIApp, limiter: RateLimiter, rules: Sequence[Rule], *, cost: int = 1,
        legacy_headers: bool = True, ietf_headers: bool = False,
    ) -> None:
        self.app, self.limiter, self.rules, self.cost = app, limiter, tuple(rules), cost
        self.legacy, self.ietf = legacy_headers, ietf_headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            checks = resolve_checks(self.rules, scope)
        except MissingKeyError as exc:
            await _reply(send, 400, {"error": "missing_key", "detail": str(exc)}, [])
            return
        if not checks:
            await self.app(scope, receive, send)
            return
        d = await self.limiter.check_many(checks, self.cost)
        items = header_items(d, legacy=self.legacy, ietf=self.ietf)
        if d.unavailable:
            await _reply(send, 503, {"error": "rate_limiter_unavailable"}, [("Retry-After", "1")])
            return
        if not d.allowed:
            await _reply(send, 429, {"error": "rate_limited", "limit": d.limit_name, "retry_after": d.retry_after_s}, items)
            return
        extra = _encode(items)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, send_with_headers)
