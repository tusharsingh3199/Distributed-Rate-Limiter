# Contributing

## Setup

```
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
docker run -d -p 6379:6379 redis:7
pytest
ruff check .
mypy
```

Tests use Redis database 15. Set `DRL_TEST_REDIS_URL` to point elsewhere. Tests that depend on time use a fake clock passed as `clock_ms`, so do not add `sleep()`.

## Layout

| Path | Contents |
|---|---|
| `src/distributed_rate_limiter/core.py` | Errors, `Rate`, `Decision`, algorithm classes |
| `src/distributed_rate_limiter/lua/engine.lua` | Atomic engine for all algorithms |
| `src/distributed_rate_limiter/limiter.py` | `RateLimiter`, `Limit`, failure handling |
| `src/distributed_rate_limiter/web.py`, `keys.py`, `fastapi_ext.py` | HTTP integration |
| `src/distributed_rate_limiter/config.py`, `server.py`, `cli.py` | Config, service, CLI |
| `deploy/`, `examples/`, `benchmarks/` | Operations, demo, load tests |

## Adding an algorithm

1. Add a class in `core.py` with a unique `name` and the next integer `kind`, and its own typed parameters.
2. Add a `plan_*` function to `engine.lua` that returns `ok`, `retry`, `rem`, and `commit`, and append it to the `planners` table at index `kind`.
3. Register it in `_ALGOS` in `config.py` and export it from `distributed_rate_limiter/__init__.py`.
4. Add tests with the fake clock, a switching-algorithm test, a TTL test, and an entry in the concurrency test parametrization.
5. Document it in `docs/choosing-an-algorithm.md`.

A plan must not write to Redis. Writes belong in `commit`, which runs only if every limit in the check passed.

## Pull requests

- Keep changes focused, with tests for behavior changes.
- `ruff check .`, `mypy`, and `pytest` must pass. CI runs them against several Python and Redis versions.
- Update `CHANGELOG.md` under Unreleased.
- Do not add built-in tiers, user registries, or admin endpoints. They are out of scope by design.
- Report vulnerabilities privately; see [SECURITY.md](SECURITY.md).
