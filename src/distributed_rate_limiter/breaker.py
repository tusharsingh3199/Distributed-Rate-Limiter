import logging
import time
from collections.abc import Callable
from typing import Literal

from distributed_rate_limiter.core import ConfigError

logger = logging.getLogger("distributed_rate_limiter.breaker")
State = Literal["closed", "open", "half_open"]


class CircuitBreaker:
    def __init__(self, failure_threshold: int = 5, reset_timeout: float = 5.0, clock: Callable[[], float] = time.monotonic) -> None:
        if failure_threshold < 1 or reset_timeout <= 0:
            raise ConfigError("failure_threshold must be >= 1 and reset_timeout must be > 0")
        self._threshold, self._reset, self._clock = failure_threshold, reset_timeout, clock
        self.state: State = "closed"
        self._failures, self._since = 0, 0.0

    def allow(self) -> bool:
        if self.state == "closed":
            return True
        now = self._clock()
        if now - self._since < self._reset:
            return False
        self._since = now
        self._move("half_open")
        return True

    def success(self) -> None:
        self._failures = 0
        self._move("closed")

    def failure(self) -> None:
        self._failures += 1
        if self.state == "half_open" or self._failures >= self._threshold:
            self._since = self._clock()
            self._move("open")

    def _move(self, state: State) -> None:
        if state != self.state:
            logger.warning("circuit breaker %s -> %s", self.state, state)
            self.state = state
