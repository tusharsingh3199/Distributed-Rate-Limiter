# Changelog

Format follows Keep a Changelog; versions follow Semantic Versioning.

## [Unreleased]

### Added
- AWS benchmark results in `benchmarks/results`: many keys, hot key, overload, library-only throughput, and Redis outage in both `allow` and `deny` modes, with dashboard screenshots and raw k6 output.

### Fixed
- README: CI badge URL and the `cd` command in the quick start.

## [0.1.0] - unreleased

### Added
- Atomic multi-limit checks in a single Lua script: quota is spent only if every limit passes.
- Fixed window, sliding window counter, and GCRA algorithms with typed parameters.
- `RateLimiter` with key prefix, cost, per-limit failure policy, narrow error handling, and an optional circuit breaker.
- Pure ASGI middleware, FastAPI dependency, trusted-proxy client IP resolution, and legacy plus opt-in IETF rate limit headers.
- YAML rules with environment substitution and strict validation, and the `drl validate` command.
- Optional authenticated standalone server with `/livez`, `/readyz`, and `/metrics`.
- Prometheus observer with bounded labels, Grafana dashboard, alert rules, Docker image, and Compose stack.
- CI matrix over Python and Redis versions, release automation, k6 and library benchmarks.