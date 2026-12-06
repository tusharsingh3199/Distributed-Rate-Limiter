import asyncio
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, Self

from redis import exceptions as rx
from redis.asyncio import Redis, RedisCluster

from distributed_rate_limiter.breaker import CircuitBreaker
from distributed_rate_limiter.core import Algorithm, ConfigError, Decision, InvalidCostError

logger = logging.getLogger("distributed_rate_limiter")
OnError = Literal["allow", "deny"]
TRANSIENT: tuple[type[BaseException], ...] = (
    rx.ConnectionError, rx.TimeoutError, rx.BusyLoadingError, rx.ReadOnlyError, rx.ClusterDownError,
    rx.TryAgainError, rx.MasterDownError, TimeoutError, ConnectionError,
)
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_SCRIPT = (Path(__file__).parent / "lua" / "engine.lua").read_text(encoding="utf-8")


@dataclass(frozen=True, slots=True)
class Limit:
    name: str
    algorithm: Algorithm
    on_error: OnError | None = None

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ConfigError(f"invalid limit name {self.name!r}; use 1-64 letters, digits, '_', '.' or '-'")
        if self.on_error not in (None, "allow", "deny"):
            raise ConfigError(f"invalid on_error {self.on_error!r}; use 'allow' or 'deny'")


class Observer(Protocol):
    def record(self, decision: Decision, limits: Sequence[Limit], elapsed_s: float) -> None: ...


class RateLimiter:
    def __init__(
        self, client: Redis | RedisCluster, *, prefix: str = "drl", on_error: OnError = "allow",
        timeout: float = 0.1, breaker: CircuitBreaker | None = None, clock_ms: Callable[[], int] | None = None,
        observers: Sequence[Observer] = (), owns_client: bool = False,
    ) -> None:
        if not prefix or any(c.isspace() for c in prefix):
            raise ConfigError("prefix must be non-empty and contain no whitespace")
        if on_error not in ("allow", "deny"):
            raise ConfigError(f"invalid on_error {on_error!r}; use 'allow' or 'deny'")
        if timeout <= 0:
            raise ConfigError("timeout must be greater than 0")
        self._client, self._prefix, self._on_error, self._timeout = client, prefix, on_error, timeout
        self._breaker, self._clock_ms, self._observers, self._owns = breaker, clock_ms, tuple(observers), owns_client
        self._script = client.register_script(_SCRIPT)

    @classmethod
    def from_url(cls, url: str, *, redis_options: dict[str, Any] | None = None, **kwargs: Any) -> Self:
        return cls(Redis.from_url(url, **(redis_options or {})), owns_client=True, **kwargs)

    async def check(self, key: str, limit: Limit, cost: int = 1) -> Decision:
        return await self.check_many([(key, limit)], cost)

    async def check_many(self, checks: Sequence[tuple[str, Limit]], cost: int = 1) -> Decision:
        keys, args = self._prepare(checks, cost)
        started = time.perf_counter()
        decision = await self._decide(keys, args, checks)
        elapsed, limits = time.perf_counter() - started, [limit for _, limit in checks]
        for observer in self._observers:
            try:
                observer.record(decision, limits, elapsed)
            except Exception:
                logger.exception("distributed_rate_limiter observer failed")
        return decision

    async def ping(self) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                await self._client.ping()
        except TRANSIENT:
            return False
        return True

    async def aclose(self) -> None:
        if self._owns:
            await self._client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def _prepare(self, checks: Sequence[tuple[str, Limit]], cost: int) -> tuple[list[str], list[int | str]]:
        if not checks:
            raise ConfigError("at least one check is required")
        if cost < 1:
            raise InvalidCostError("cost must be at least 1")
        keys: list[str] = []
        args: list[int | str] = [len(checks), "" if self._clock_ms is None else self._clock_ms()]
        for identity, limit in checks:
            a = limit.algorithm
            if not identity:
                raise ConfigError("key must not be empty")
            if cost > a.capacity:
                raise InvalidCostError(f"cost {cost} exceeds capacity {a.capacity} of limit {limit.name!r}")
            keys.append(f"{self._prefix}:{a.name}:{limit.name}:{identity}")
            args += (a.kind, a.rate.limit, a.rate.window_ms, a.burst, cost)
        if len(set(keys)) != len(keys):
            raise ConfigError("duplicate limit and key pair in one check")
        return keys, args

    async def _decide(self, keys: list[str], args: list[int | str], checks: Sequence[tuple[str, Limit]]) -> Decision:
        b = self._breaker
        if b is not None and not b.allow():
            return self._degraded(checks)
        try:
            async with asyncio.timeout(self._timeout):
                raw = await self._script(keys=keys, args=args)
        except TRANSIENT as exc:
            logger.debug("redis unavailable: %r", exc)
            if b is not None:
                b.failure()
            return self._degraded(checks)
        if b is not None:
            b.success()
        return self._parse(raw, checks)

    def _degraded(self, checks: Sequence[tuple[str, Limit]]) -> Decision:
        deny = any((limit.on_error or self._on_error) == "deny" for _, limit in checks)
        return Decision(not deny, 0, 0, 0, 0, checks[0][1].name, "fail_closed" if deny else "fail_open")

    @staticmethod
    def _parse(raw: Sequence[int], checks: Sequence[tuple[str, Limit]]) -> Decision:
        remaining = [int(v) for v in raw[3:]]
        if int(raw[0]) == 1:
            index = min(range(len(remaining)), key=remaining.__getitem__)
            retry, left = 0, remaining[index]
        else:
            index, retry, left = max(int(raw[1]), 1) - 1, int(raw[2]), 0
        limit = checks[index][1]
        return Decision(int(raw[0]) == 1, limit.algorithm.capacity, left, retry, limit.algorithm.rate.window_ms, limit.name)