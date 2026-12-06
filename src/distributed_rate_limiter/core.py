import math
import re
from dataclasses import dataclass
from typing import ClassVar, Literal, Self


class RateLimiterError(Exception): pass
class ConfigError(RateLimiterError, ValueError): pass
class InvalidCostError(RateLimiterError, ValueError): pass


class MissingKeyError(RateLimiterError):
    def __init__(self, rule: str, key: str) -> None:
        super().__init__(f"rule {rule!r} requires a value for key {key!r}")


_SPEC = (
    (1, "ms"), (1000, "s sec second seconds"), (60_000, "m min minute minutes"),
    (3_600_000, "h hr hour hours"), (86_400_000, "d day days"),
)
_UNITS = {name: ms for ms, names in _SPEC for name in names.split()}
_RATE = re.compile(r"(\d+)\s*/\s*(\d+)?\s*([a-z]+)", re.IGNORECASE)
Source = Literal["redis", "fail_open", "fail_closed"]


@dataclass(frozen=True, slots=True)
class Rate:
    limit: int
    window_ms: int

    def __post_init__(self) -> None:
        if self.limit < 1 or self.window_ms < 1:
            raise ConfigError("rate limit and window must be at least 1")

    @classmethod
    def parse(cls, value: str) -> Self:
        m = _RATE.fullmatch(value.strip())
        unit = _UNITS.get(m.group(3).lower()) if m else None
        if m is None or unit is None:
            raise ConfigError(f"invalid rate {value!r}; expected forms like '100/min' or '5/30s'")
        return cls(int(m.group(1)), unit * int(m.group(2) or 1))

    def __str__(self) -> str:
        return f"{self.limit}/{self.window_ms}ms"


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_ms: int
    window_ms: int
    limit_name: str
    source: Source = "redis"

    @property
    def retry_after_s(self) -> int:
        return max(1, math.ceil(self.retry_after_ms / 1000)) if self.retry_after_ms > 0 else 0

    @property
    def unavailable(self) -> bool:
        return self.source == "fail_closed"

    @property
    def degraded(self) -> bool:
        return self.source != "redis"


class Algorithm:
    name: ClassVar[str]
    kind: ClassVar[int]
    burst = 0

    def __init__(self, rate: Rate | str) -> None:
        self.rate = rate if isinstance(rate, Rate) else Rate.parse(rate)

    @property
    def capacity(self) -> int:
        return self.rate.limit

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.rate})"


class FixedWindow(Algorithm):
    name, kind = "fixed_window", 1


class SlidingWindowCounter(Algorithm):
    name, kind = "sliding_window_counter", 2


class GCRA(Algorithm):
    name, kind = "gcra", 3

    def __init__(self, rate: Rate | str, burst: int | None = None) -> None:
        super().__init__(rate)
        self.burst = self.rate.limit if burst is None else burst
        if self.burst < 1:
            raise ConfigError("gcra burst must be at least 1")

    @property
    def capacity(self) -> int:
        return self.burst
