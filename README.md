<div align="center">

# Distributed Rate Limiter

**Atomic, multi-limit rate limiting for Python services, backed by Redis and Lua.**

[![CI](https://github.com/tusharsingh3199/Distributed-Rate-Limiter/actions/workflows/ci.yml/badge.svg)](https://github.com/tusharsingh3199/Distributed-Rate-Limiter/actions/workflows/ci.yml)
![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue.svg)
![Redis](https://img.shields.io/badge/redis-6.2%20%7C%207.4%20%7C%208.0-red.svg)

</div>

> > **Status: alpha (0.1.0).** Correctness is tested against a real Redis in CI. Benchmarks on AWS (2 vCPU, full stack) are published in [benchmarks/README.md](benchmarks/README.md).

## Table of contents

- [Overview](#overview)
- [Features](#features)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Project structure](#project-structure)
- [Getting started](#getting-started)
- [Using it in your project](#using-it-in-your-project)
- [API reference](#api-reference)
- [Algorithms](#algorithms)
- [Observability](#observability)
- [Reliability and failure behavior](#reliability-and-failure-behavior)
- [Security](#security)
- [Testing and CI/CD](#testing-and-cicd)
- [Benchmarking](#benchmarking)
- [Known limitations and roadmap](#known-limitations-and-roadmap)
- [Contributing and license](#contributing-and-license)

## Overview

Most services need more than one limit at once: per user, per IP, and a global safety net. Checking them one after another wastes quota (a request blocked by limit B has already been counted against limit A) and breaks under concurrency.

Distributed Rate Limiter evaluates **all limits for a request in one atomic Redis script**. Quota is spent only if every limit passes, a denied request consumes nothing, and every application replica sees the same state through a single Redis round trip.

It is a library first (ASGI middleware, FastAPI dependency, plain async API), with an optional authenticated HTTP service for non-Python callers.

## Features

- **Atomic multi-limit checks:** all-or-nothing quota spending in a single `EVALSHA`.
- **Three algorithms, chosen per limit:** fixed window, sliding window counter, GCRA, each with typed parameters.
- **Correct under concurrency:** tests send 200 simultaneous requests at a limit of 50 and require exactly 50 to pass.
- **Failure policy per limit:** `allow` or `deny` when Redis is unavailable, plus a circuit breaker. Only Redis and timeout errors count as outages; bugs are never hidden as fail-open.
- **Safe client identification:** trusted-proxy aware client IP resolution, IPv6 grouped by /64, hashed header and path keys.
- **Standards-friendly responses:** `429` with `Retry-After`, `X-RateLimit-*`, and opt-in IETF `RateLimit` headers.
- **Config as code:** YAML rules with `${ENV}` substitution and strict validation.
- **Observable by default:** Prometheus metrics with bounded labels, a provisioned Grafana dashboard, and alert rules.
- **No product assumptions:** no tiers, API-key registry, or admin API. You decide who gets which limit.

## Architecture

### System overview

```mermaid
flowchart LR
    subgraph Clients
        C1["Browsers and mobile apps"]
        C2["Services and CLIs"]
    end
    subgraph Edge
        N["nginx<br/>load balancer"]
    end
    subgraph App["Application replicas (stateless)"]
        A1["App 1<br/>RateLimitMiddleware"]
        A2["App 2<br/>RateLimitMiddleware"]
        A3["App N<br/>RateLimitMiddleware"]
    end
    subgraph Data
        R[("Redis<br/>Lua engine and counters")]
    end
    subgraph Monitoring
        P["Prometheus"]
        X["redis_exporter"]
        G["Grafana"]
    end
    C1 --> N
    C2 --> N
    N --> A1 & A2 & A3
    A1 & A2 & A3 -- "one EVALSHA per request" --> R
    P -- "scrape /metrics" --> A1 & A2 & A3
    P -- scrape --> X
    X --> R
    G -- query --> P
```

Replicas hold no state. All counters live in Redis, so you scale the application by adding replicas.

### Request flow

```mermaid
sequenceDiagram
    participant C as Client
    participant M as RateLimitMiddleware
    participant L as RateLimiter
    participant R as Redis
    C->>M: HTTP request
    M->>M: match rules, derive keys (IP, hashed header)
    M->>L: check_many(checks, cost)
    L->>R: EVALSHA engine.lua (all keys)
    R-->>L: allowed, binding limit, retry, remaining
    L-->>M: Decision
    alt allowed
        M->>C: application response + rate limit headers
    else denied
        M->>C: 429 + Retry-After
    else Redis unavailable and policy is deny
        M->>C: 503 + Retry-After
    end
```

### Inside the Lua engine

```mermaid
flowchart TD
    S["Receive N limits"] --> P1["Plan limit 1 (read only)"]
    P1 --> P2["Plan limit 2 (read only)"]
    P2 --> PN["Plan limit N (read only)"]
    PN --> D{"All allowed?"}
    D -- yes --> W["Commit every write"]
    D -- no --> Z["Write nothing, report the binding limit"]
    W --> O["Return decision and remaining"]
    Z --> O
```

Redis runs the script atomically, and the clock comes from Redis `TIME`, so replica clock drift cannot affect decisions.

### Library layers

```mermaid
flowchart TB
    subgraph Integrations
        MW["web.py<br/>ASGI middleware, rules, headers"]
        FA["fastapi_ext.py<br/>route dependency"]
        CF["config.py<br/>YAML rules"]
        SV["server.py, cli.py<br/>HTTP service"]
        KY["keys.py<br/>client IP, key functions"]
    end
    subgraph Core
        RL["limiter.py<br/>RateLimiter, Limit"]
        BR["breaker.py<br/>circuit breaker"]
        CO["core.py<br/>Rate, Decision, algorithms"]
    end
    LU["lua/engine.lua<br/>atomic engine"]
    MT["metrics.py<br/>Prometheus observer"]
    RD[("Redis")]
    MW --> RL
    FA --> RL
    CF --> MW
    SV --> CF
    KY --> MW
    RL --> BR
    RL --> CO
    RL --> LU
    LU --> RD
    MT -. observes .-> RL
```

The core depends only on `redis`, so it runs without FastAPI, YAML, or Prometheus installed.

### Redis data model

Keys follow `{prefix}:{algorithm}:{limit}:{identity}`. The algorithm is part of the key, so changing a limit's algorithm can never hit a `WRONGTYPE` error on old data. Every key has a TTL.

| Algorithm | Redis type | Stored | TTL |
|---|---|---|---|
| `fixed_window` | hash | window id `w`, count `c` | 2 x window |
| `sliding_window_counter` | hash | window id `w`, current `c`, previous `p` | 2 x window |
| `gcra` | string | theoretical arrival time (ms) | until that time has passed |

More design detail: [docs/architecture.md](docs/architecture.md).

## Tech stack

| Area | Technology |
|---|---|
| Language | Python 3.11+ (container image on 3.14) |
| Core engine | Redis 6.2+ with Lua scripting |
| Redis client | redis-py (asyncio), optional hiredis |
| Web | ASGI, FastAPI, uvicorn, Pydantic |
| Config | YAML (PyYAML) with environment substitution |
| Metrics | prometheus-client, Prometheus, Grafana, redis_exporter |
| Containers | Docker (multi-stage, non-root), Docker Compose, nginx |
| Testing | pytest, pytest-asyncio, pytest-cov, httpx |
| Quality | ruff, mypy (strict) |
| Load testing | k6, plus an in-process decisions benchmark |
| Packaging | hatchling, PyPI, GHCR |
| CI/CD | GitHub Actions, Trivy, CodeQL, Dependabot |

## Project structure

```
Distributed-Rate-Limiter/
├── src/distributed_rate_limiter/
│   ├── core.py             Rate, Decision, errors, the three algorithms
│   ├── limiter.py          RateLimiter, Limit, failure handling
│   ├── breaker.py          Circuit breaker
│   ├── lua/engine.lua      Atomic multi-limit engine
│   ├── keys.py             Client IP resolution and key functions
│   ├── web.py              Rules, headers, pure ASGI middleware
│   ├── fastapi_ext.py      Per-route FastAPI dependency
│   ├── config.py           YAML loading and validation
│   ├── server.py           Optional authenticated HTTP service
│   ├── cli.py              `drl serve` and `drl validate`
│   └── metrics.py          Prometheus observer
├── examples/
│   ├── demo_app.py         FastAPI app using the middleware
│   └── rules.yaml          Example rules
├── deploy/
│   ├── nginx.conf          Load balancer
│   ├── prometheus.yml      Scrape config
│   ├── alerts.yml          Alert rules
│   └── grafana/            Datasource, dashboard provider, dashboard JSON
├── benchmarks/
│   ├── decisions.py        Library-only throughput
│   ├── k6/                 many_keys, hot_key, spike, flood
│   └── README.md           Methodology and results template
├── tests/                  Unit, concurrency, failure, HTTP, server tests
├── docs/                   Architecture, algorithms, failure modes, configuration
├── .github/                CI, release, CodeQL, Dependabot, templates
├── Dockerfile
├── docker-compose.yml
└── pyproject.toml
```

## Getting started

### Prerequisites

- Docker and Docker Compose (for the full stack), or Python 3.11+ and a Redis 6.2+ instance
- `curl` for the examples

### Run the full stack

```bash
git clone https://github.com/tusharsingh3199/Distributed-Rate-Limiter.git
cd Distributed-Rate-Limiter
docker compose up --build -d
```

| Service | URL | Notes |
|---|---|---|
| API (through nginx) | http://localhost:8080 | Demo app with 2 replicas |
| Prometheus | http://localhost:9090 | Scrapes every replica and Redis |
| Grafana | http://localhost:3000 | Login `admin` / `admin`, dashboard provisioned |

Try it:

```bash
curl -i http://localhost:8080/api/items -H "X-API-Key: demo"
for i in $(seq 1 7); do curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8080/login; done
```

The login rule allows 5 requests per minute per client IP, so the last two return `429`. Locally, Docker routes requests through a private gateway address, so all your requests share one IP bucket. That is expected on a laptop.

Tunables passed through Compose: `APP_REPLICAS`, `IP_RATE`, `IP_BURST`, `GRAFANA_PASSWORD`, `DRL_TOKENS`. After changing `APP_REPLICAS`, run `docker compose restart nginx` so it picks up the new replicas.

Note: the example limits in `examples/rules.yaml` are set very high so load tests aren't throttled. Lower `IP_RATE` and `IP_BURST` to see limiting in action.

### Run locally without Docker

```bash
docker run -d -p 6379:6379 redis:7-alpine
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn examples.demo_app:app --port 8000
```

### Test

```bash
pytest                    # needs Redis on localhost:6379 (uses database 15)
ruff check .
mypy
```

Set `DRL_TEST_REDIS_URL` to use a different Redis for tests.

### Build

```bash
python -m build                                        # wheel and sdist in dist/
docker build -t distributed-rate-limiter .             # runtime image
```

### Install the package

```bash
pip install distributed-rate-limiter                   # library only
pip install "distributed-rate-limiter[server]"         # middleware helpers, YAML, metrics, HTTP service
```

Extras: `yaml`, `fastapi`, `prometheus`, `hiredis`, `server` (all of them).

## Using it in your project

### 1. As a library

```python
from distributed_rate_limiter import GCRA, FixedWindow, Limit, RateLimiter

limiter = RateLimiter.from_url("redis://localhost:6379/0", prefix="myapp", on_error="allow")
per_user = Limit("user", GCRA("100/min", burst=20))
per_ip = Limit("ip", FixedWindow("1000/min"))

decision = await limiter.check_many([("user:42", per_user), ("ip:203.0.113.7", per_ip)])
if not decision.allowed:
    print(decision.limit_name, decision.retry_after_s)
await limiter.aclose()
```

### 2. As FastAPI or ASGI middleware

```python
from fastapi import Depends, FastAPI

from distributed_rate_limiter import GCRA, Limit, RateLimiter, SlidingWindowCounter
from distributed_rate_limiter.fastapi_ext import RateLimit, attach
from distributed_rate_limiter.keys import ClientIP, header_key, ip_key
from distributed_rate_limiter.web import Check, RateLimitMiddleware, Rule

limiter = RateLimiter.from_url("redis://localhost:6379/0")
resolver = ClientIP(trusted_proxies=["10.0.0.0/8"])
api = Rule("api", (
    Check(Limit("key", GCRA("100/min", burst=20)), header_key("X-API-Key"), "header:X-API-Key"),
    Check(Limit("ip", GCRA("1000/min")), ip_key(resolver), "ip"),
), path="/api/*")

app = FastAPI()
app.add_middleware(RateLimitMiddleware, limiter=limiter, rules=[api])
attach(app, limiter)
login = Limit("login", SlidingWindowCounter("5/min"), on_error="deny")


@app.post("/login", dependencies=[Depends(RateLimit(("ip", login), resolver=resolver))])
async def do_login() -> dict[str, bool]:
    return {"ok": True}
```

> Always pair a header-based key with an `ip` check. Clients can rotate header values freely; the IP limit in the same atomic check is what stops that.

### 3. With rules in a YAML file

```yaml
redis: {url: "${REDIS_URL:-redis://localhost:6379/0}"}
prefix: "{myapp}"
trusted_proxies: ["10.0.0.0/8"]
limits:
  per_key: {algorithm: gcra, rate: 100/min, burst: 20}
  per_ip: {algorithm: gcra, rate: 1000/min}
  login: {algorithm: sliding_window_counter, rate: 5/min, on_error: deny}
rules:
  - name: login
    match: {path: /login, methods: [POST]}
    checks: [{limit: login, key: ip}]
  - name: api
    match: {path: "/api/*"}
    checks: [{limit: per_key, key: "header:X-API-Key"}, {limit: per_ip, key: ip}]
```

```python
from distributed_rate_limiter.config import create_limiter, load_config

config = load_config("rules.yaml")
app.add_middleware(RateLimitMiddleware, limiter=create_limiter(config), rules=config.rules)
```

Validate in CI with `drl validate rules.yaml`. Full reference: [docs/configuration.md](docs/configuration.md).

### 4. From any language, over HTTP

```bash
export DRL_TOKENS="$(openssl rand -hex 24)"
drl serve --config rules.yaml --host 0.0.0.0 --port 8080

curl -X POST http://localhost:8080/v1/check \
  -H "Authorization: Bearer $DRL_TOKENS" -H "Content-Type: application/json" \
  -d '{"checks":[{"limit":"login","key":"203.0.113.7"}],"cost":1}'
```

Run it behind TLS. The endpoint can spend other callers' quota.

## API reference

### Python API

| Object | Purpose |
|---|---|
| `RateLimiter(client, *, prefix, on_error, timeout, breaker, clock_ms, observers)` | Main entry point. Also `RateLimiter.from_url(url, redis_options=None, **kwargs)` |
| `await limiter.check(key, limit, cost=1)` | Check one limit |
| `await limiter.check_many([(key, limit), ...], cost=1)` | Atomic all-or-nothing check of several limits |
| `await limiter.ping()` / `await limiter.aclose()` | Health probe, shutdown (also usable with `async with`) |
| `Limit(name, algorithm, on_error=None)` | A named limit with an optional per-limit failure policy |
| `FixedWindow(rate)`, `SlidingWindowCounter(rate)`, `GCRA(rate, burst=None)` | Algorithms. `rate` is `"100/min"`, `"10/s"`, `"5/30s"`, or a `Rate` |
| `CircuitBreaker(failure_threshold=5, reset_timeout=5.0)` | Skip Redis after repeated failures |
| `PrometheusObserver(registry, namespace)` | Metrics observer (`distributed_rate_limiter.metrics`) |
| `RateLimiterError`, `ConfigError`, `InvalidCostError`, `MissingKeyError` | Exceptions |

`Decision` fields: `allowed`, `limit`, `remaining`, `retry_after_ms`, `window_ms`, `limit_name`, `source`, with helpers `retry_after_s`, `degraded`, `unavailable`. `source` is `redis`, `fail_open`, or `fail_closed`.

### HTTP behavior of the middleware and dependency

| Status | When | Body |
|---|---|---|
| `429` | A limit denied the request | `{"error":"rate_limited","limit":"<name>","retry_after":<seconds>}` |
| `503` | Redis unavailable and a limit's policy is `deny` | `{"error":"rate_limiter_unavailable"}` with `Retry-After: 1` |
| `400` | A `required` key could not be derived | `{"error":"missing_key","detail":"..."}` |

Headers on allowed and denied responses: `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `Retry-After` on denials. With `ietf_headers=True`, `RateLimit-Policy` and `RateLimit` are added; the IETF specification is still an Internet-Draft, so treat those as experimental. Degraded decisions carry no headers.

### Standalone server endpoints

Started with `drl serve`. Interactive API docs are disabled.

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/v1/check` | Bearer token | Check one or more limits atomically |
| `GET` | `/livez` | none | Process is up |
| `GET` | `/readyz` | none | `200` if Redis answers, else `503` |
| `GET` | `/metrics` | none | Prometheus metrics, only when `DRL_METRICS=1` |

**`POST /v1/check`**

Request:

```json
{"checks": [{"limit": "login", "key": "203.0.113.7"}], "cost": 1}
```

`checks` holds 1 to 16 items, `limit` must exist in the config, `key` is up to 256 characters, `cost` is 1 to 10000 (default 1).

Response `200` (note that a quota denial is still `200` with `allowed: false`):

```json
{"allowed": false, "limit_name": "login", "limit": 5, "remaining": 0,
 "retry_after_ms": 41250, "window_ms": 60000, "source": "redis"}
```

| Status | Meaning |
|---|---|
| `200` | Decision returned, see `allowed` |
| `401` | Missing or wrong bearer token |
| `422` | Unknown limit, cost above the limit's capacity, or invalid body |
| `503` | Redis unavailable and policy is `deny` (`source: fail_closed`) |

Server environment: `DRL_CONFIG` (set by `--config`), `DRL_TOKENS` (comma-separated, each 16+ characters), `DRL_METRICS` (`1` to enable `/metrics`).

### Demo app endpoints (`examples/demo_app.py`)

| Method | Path | Behavior |
|---|---|---|
| `GET` | `/api/items` | Limited per `X-API-Key`, per IP, and globally in one check |
| `POST` | `/login` | 5 per minute per IP, `503` if Redis is down |
| `GET` | `/livez` | Health probe (used by Compose) |
| `GET` | `/metrics` | Prometheus metrics (blocked at nginx, scraped directly) |

## Algorithms

| Algorithm | State per key | Allows bursts | Best for |
|---|---|---|---|
| `FixedWindow` | 2 fields | up to 2x at window edges | Coarse quotas, daily or monthly caps |
| `SlidingWindowCounter` | 3 fields | Bounded, approximate | Login and abuse limits |
| `GCRA` | 1 number | Up to `burst`, then smooth | Public APIs, per-key limits, weighted cost |

For the same rate and burst, GCRA admits essentially the same traffic as a token bucket, so no separate token bucket is provided. Details and selection guidance: [docs/choosing-an-algorithm.md](docs/choosing-an-algorithm.md).

## Observability

| Metric | Labels | Meaning |
|---|---|---|
| `drl_decisions_total` | `limit`, `algorithm`, `outcome` | Decisions; `outcome` is `allowed`, `denied`, `fail_open`, or `fail_closed` |
| `drl_check_duration_seconds` | `source` | Latency of a check, including the Redis round trip |

Labels come only from limit names you define, never from client input, so cardinality stays bounded. Separate `fail_open` and `fail_closed` outcomes let you see when limits are not being enforced.

The provisioned Grafana dashboard shows decisions per second by outcome and by limit, deny ratio, p50/p95/p99 check latency, degraded decisions, replicas up, and Redis clients, commands, and memory. Alert rules in `deploy/alerts.yml` cover fail-open, fail-closed, high deny ratio, slow checks, instance down, and Redis down.

Keep one uvicorn worker per container when scraping metrics, and scale with replicas.

## Reliability and failure behavior

| Event | Behavior |
|---|---|
| Redis unreachable or slow | The limit's `on_error` policy applies: `allow` proceeds, `deny` returns `503` |
| Repeated failures | Circuit breaker opens, skips Redis, then probes |
| Script or protocol error | Raised to the caller, never treated as an outage |
| Redis restart without persistence | Counters reset, clients get a fresh quota |
| Eviction under `maxmemory` | Use `volatile-lru` or `noeviction`; the Compose Redis uses `volatile-lru` |

Full table with detection and alerting: [docs/failure-modes.md](docs/failure-modes.md).

## Security

- Trusted-proxy handling: `X-Forwarded-For` is honored only from configured proxy CIDRs.
- Header and path keys are hashed to a fixed size. Pair them with an `ip` check, since clients control the values.
- The HTTP service requires a bearer token (16+ characters, constant-time comparison) and disables interactive docs.
- The container runs as a non-root user.
- Use `rediss://` and Redis authentication in production, and do not expose `/metrics` publicly.

Deployment checklist and reporting process: [SECURITY.md](SECURITY.md).

## Testing and CI/CD

- **Tests:** algorithm behavior with a fake clock (no `sleep()`), atomicity under 200 concurrent requests, multi-limit all-or-nothing, failure policies and the circuit breaker, key and proxy handling, config validation, ASGI, FastAPI, the HTTP service, and metrics.
- **CI (GitHub Actions):** ruff, mypy, pytest on Python 3.11 to 3.14 and Redis 6.2, 7.4, and 8.0, then a Docker build, Trivy scan, and a Compose smoke test.
- **Release:** pushing a `v*` tag publishes to PyPI and GHCR and creates a GitHub release.
- **Security automation:** CodeQL and Dependabot.

## Benchmarking

Measured on AWS (ap-southeast-2): the load generator (k6) on one 2-vCPU instance, and the app (4 replicas), nginx and Redis together on another. Full method, raw data and screenshots are in [benchmarks/README.md](benchmarks/README.md).

| Scenario | Result |
|---|---|
| 1,000 req/s through nginx, 3 runs (median) | p50 1.20 ms, p95 7.9 ms, p99 21 ms, 0% errors |
| 1,200 req/s (median of 3) | p95 83 ms, p99 214 ms, 0% errors; tail latency degrades |
| Overload (5,000 req/s offered) | throughput plateaus near 1,235 req/s |
| Library only (`decisions.py`, one process) | about 8,000–8,300 decisions/s |
| Redis outage, `allow` | 0% errors, requests continue unlimited |
| Redis outage, `deny` | 503s while Redis is down; breaker recovered within ~3 s of Redis returning |

These are single-host numbers on 2 vCPUs, not production capacity.

## Known limitations and roadmap

**Limitations**

- Redis is a single point of failure unless you run it with replication, and failover can briefly over-admit.
- Redis Cluster needs a hash-tag prefix such as `"{myapp}"` so multi-limit keys share a slot. That places all keys on one node, so Cluster gives availability, not extra throughput.
- A check that times out may still run on Redis and spend quota.
- The circuit breaker and Prometheus metrics are per process.
- Sliding window counter is an approximation, and fixed window allows a boundary burst.
- Async only, no in-memory backend, no Django or Flask integration.

**Ideas, not commitments**

- Sliding window log, client-side sharding by identity, local deny cache
- Redis Sentinel and Cluster test jobs, Helm chart
- Envoy rate limit service protocol, sync API, Go and Node clients

## Contributing and license

Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md). Release notes are in [CHANGELOG.md](CHANGELOG.md).

Licensed under the [MIT License](LICENSE).
