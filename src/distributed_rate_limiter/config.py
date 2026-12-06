import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from distributed_rate_limiter.breaker import CircuitBreaker
from distributed_rate_limiter.core import GCRA, Algorithm, ConfigError, FixedWindow, SlidingWindowCounter
from distributed_rate_limiter.keys import ClientIP, parse_key_spec
from distributed_rate_limiter.limiter import Limit, Observer, OnError, RateLimiter
from distributed_rate_limiter.web import Check, Rule

_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_ALGOS: dict[str, type[Algorithm]] = {"fixed_window": FixedWindow, "sliding_window_counter": SlidingWindowCounter, "gcra": GCRA}


@dataclass(frozen=True, slots=True)
class Config:
    redis_url: str
    prefix: str
    on_error: OnError
    timeout: float
    resolver: ClientIP
    breaker: CircuitBreaker | None
    limits: dict[str, Limit]
    rules: tuple[Rule, ...]


def _substitute(text: str) -> str:
    def replace(m: re.Match[str]) -> str:
        value = os.environ.get(m.group(1), m.group(2))
        if value is None:
            raise ConfigError(f"environment variable {m.group(1)} is not set")
        return value
    return _ENV.sub(replace, text)


def _map(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: expected a mapping")
    return value


def _only(data: dict[str, Any], allowed: set[str], path: str) -> None:
    extra = sorted(str(k) for k in set(data) - allowed)
    if extra:
        raise ConfigError(f"{path}: unknown keys {extra}")


def _str(data: dict[str, Any], key: str, path: str, default: str | None = None) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{path}.{key}: expected a non-empty string")
    return value


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _positive(value: Any, path: str, integer: bool = False) -> float:
    ok = _int(value) if integer else isinstance(value, int | float) and not isinstance(value, bool)
    if not ok or value <= 0:
        raise ConfigError(f"{path}: expected {'an integer' if integer else 'a number'} > 0")
    return float(value)


def _policy(value: Any, path: str) -> OnError | None:
    if value is None:
        return None
    if value == "allow":
        return "allow"
    if value == "deny":
        return "deny"
    raise ConfigError(f"{path}: expected 'allow' or 'deny'")


def _limit(name: str, data: Any, path: str) -> Limit:
    spec = _map(data, path)
    _only(spec, {"algorithm", "rate", "burst", "on_error"}, path)
    kind = spec.get("algorithm")
    if kind not in _ALGOS:
        raise ConfigError(f"{path}.algorithm: expected one of {sorted(_ALGOS)}")
    if "burst" in spec and kind != "gcra":
        raise ConfigError(f"{path}.burst: only valid for gcra")
    burst = spec.get("burst")
    if burst is not None and not _int(burst):
        raise ConfigError(f"{path}.burst: expected an integer")
    try:
        rate = _str(spec, "rate", path)
        algorithm = GCRA(rate, burst) if kind == "gcra" else _ALGOS[kind](rate)
        return Limit(name, algorithm, _policy(spec.get("on_error"), f"{path}.on_error"))
    except ConfigError as exc:
        raise ConfigError(str(exc) if str(exc).startswith(path) else f"{path}: {exc}") from exc


def _rule(data: Any, path: str, limits: dict[str, Limit], resolver: ClientIP) -> Rule:
    spec = _map(data, path)
    _only(spec, {"name", "match", "checks"}, path)
    match = _map(spec.get("match", {}), f"{path}.match")
    _only(match, {"path", "methods"}, f"{path}.match")
    methods = match.get("methods")
    if methods is not None and not (isinstance(methods, list) and all(isinstance(m, str) for m in methods)):
        raise ConfigError(f"{path}.match.methods: expected a list of strings")
    raw = spec.get("checks")
    if not isinstance(raw, list) or not raw:
        raise ConfigError(f"{path}.checks: expected a non-empty list")
    checks = []
    for i, item in enumerate(raw):
        cp = f"{path}.checks[{i}]"
        c = _map(item, cp)
        _only(c, {"limit", "key", "required"}, cp)
        if not isinstance(c.get("limit"), str) or c["limit"] not in limits:
            raise ConfigError(f"{cp}.limit: unknown limit {c.get('limit')!r}")
        key = _str(c, "key", cp)
        if not isinstance(c.get("required", False), bool):
            raise ConfigError(f"{cp}.required: expected true or false")
        try:
            checks.append(Check(limits[c["limit"]], parse_key_spec(key, resolver), key, c.get("required", False)))
        except ConfigError as exc:
            raise ConfigError(f"{cp}.key: {exc}") from exc
    return Rule(_str(spec, "name", path), tuple(checks), _str(match, "path", f"{path}.match", "*"), frozenset(m.upper() for m in methods) if methods else None)


def _breaker(value: Any) -> CircuitBreaker | None:
    spec = _map({} if value is None else value, "breaker")
    _only(spec, {"enabled", "failure_threshold", "reset_timeout"}, "breaker")
    if spec.get("enabled", True) is False:
        return None
    threshold = _positive(spec.get("failure_threshold", 5), "breaker.failure_threshold", True)
    return CircuitBreaker(int(threshold), _positive(spec.get("reset_timeout", 5.0), "breaker.reset_timeout"))


def parse_config(data: Any) -> Config:
    root = _map(data, "config")
    _only(root, {"redis", "prefix", "on_error", "timeout", "trusted_proxies", "breaker", "limits", "rules"}, "config")
    redis = _map(root.get("redis", {}), "redis")
    _only(redis, {"url"}, "redis")
    proxies = root.get("trusted_proxies", [])
    if not isinstance(proxies, list) or not all(isinstance(p, str) for p in proxies):
        raise ConfigError("trusted_proxies: expected a list of CIDR strings")
    resolver = ClientIP(proxies)
    limits = {str(n): _limit(str(n), s, f"limits.{n}") for n, s in _map(root.get("limits", {}), "limits").items()}
    raw_rules = root.get("rules", [])
    if not isinstance(raw_rules, list):
        raise ConfigError("rules: expected a list")
    return Config(
        _str(redis, "url", "redis", "redis://localhost:6379/0"), _str(root, "prefix", "config", "drl"),
        _policy(root.get("on_error", "allow"), "on_error") or "allow", _positive(root.get("timeout", 0.1), "timeout"),
        resolver, _breaker(root.get("breaker")), limits,
        tuple(_rule(r, f"rules[{i}]", limits, resolver) for i, r in enumerate(raw_rules)),
    )


def load_config(path: str | Path) -> Config:
    try:
        import yaml
    except ImportError as exc:
        raise ConfigError("pyyaml is required: pip install 'distributed-rate-limiter[yaml]'") from exc
    try:
        text = Path(path).read_text(encoding="utf-8")
        data = yaml.safe_load(_substitute(text))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    return parse_config({} if data is None else data)


def create_limiter(config: Config, observers: Sequence[Observer] = ()) -> RateLimiter:
    return RateLimiter.from_url(
        config.redis_url, prefix=config.prefix, on_error=config.on_error, timeout=config.timeout,
        breaker=config.breaker, observers=observers,
    )