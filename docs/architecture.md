# Architecture

## Layers

1. **Core:** `RateLimiter`, `Limit`, `Decision`, the algorithms, the circuit breaker. Depends only on `redis`.
2. **Engine:** one Lua script (`src/distributed_rate_limiter/lua/engine.lua`) that runs all algorithms atomically.
3. **Integrations:** key functions and trusted-proxy handling (`keys.py`), rules, headers and the ASGI middleware (`web.py`), the FastAPI dependency (`fastapi_ext.py`), YAML config (`config.py`).
4. **Optional service and operations:** the HTTP server and CLI, Prometheus observer, Docker, Compose, Grafana, CI.

Each layer imports only from layers above it in this list, so the core runs without FastAPI, YAML, or Prometheus installed.

## Request flow

```mermaid
sequenceDiagram
  participant C as Client
  participant M as RateLimitMiddleware
  participant L as RateLimiter
  participant R as Redis
  C->>M: HTTP request
  M->>M: match rules, build keys (IP, hashed header)
  M->>L: check_many(checks, cost)
  L->>R: EVALSHA engine.lua (all keys)
  R-->>L: allowed, binding limit, retry, remaining
  L-->>M: Decision
  alt allowed
    M->>C: app response plus rate limit headers
  else denied
    M->>C: 429 plus Retry-After
  end
```

## The Lua contract

- **KEYS:** one key per limit: `{prefix}:{algorithm}:{limit name}:{identity}`.
- **ARGV:** `count`, `now_ms` (empty in production), then five values per limit: `kind`, `limit`, `window_ms`, `burst`, `cost`.
- **Returns:** `{allowed, binding_index, retry_ms, remaining_1 .. remaining_n}`.

The script has two phases. Each limit first computes a plan (allowed or not, retry time, remaining) without writing. Only if every plan is allowed does the script commit all of them. That is what makes a denial consume nothing.

## Design decisions

| Decision | Reason |
|---|---|
| Lua for the whole check | Read-check-write must be indivisible. A Python-side read followed by a write lets concurrent requests all pass. |
| Algorithm name inside the key | Switching a limit's algorithm cannot hit a `WRONGTYPE` error on old keys. |
| Redis `TIME`, not the app clock | Replica clocks drift. `clock_ms` exists only so tests are deterministic. |
| One script for all algorithms | A multi-limit check may mix algorithms and must stay a single atomic call. |
| TTL on every key | Idle keys expire: window algorithms after twice the window, GCRA once the arrival time has passed. |
| Hashed header and path keys | Bounds key size. It does not bound variety, so pair with an IP check. |
| Rules in a file, not Redis | Config is reviewable, versioned, and identical on every replica. No admin API to protect. |
| Pure ASGI middleware | Avoids per-request overhead of `BaseHTTPMiddleware`. |
| No in-memory backend | A second backend would need its own algorithm implementations and tests, and could drift from the Lua one. |

## Failure handling

```mermaid
flowchart TD
  A[check_many] --> B{breaker open?}
  B -- yes --> F[degraded decision]
  B -- no --> C[run script with timeout]
  C -- ok --> D[parse decision, breaker success]
  C -- Redis or timeout error --> E[breaker failure] --> F
  C -- any other error --> G[raise to caller]
  F --> H{on_error of any limit is deny?}
  H -- yes --> I[fail_closed: middleware returns 503]
  H -- no --> J[fail_open: request proceeds, no headers]
```

Only connection, timeout, loading, read-only, and cluster-state errors count as an outage. Everything else, such as a script error, propagates so bugs are not hidden as fail-open.

## Observability

`PrometheusObserver` records two series: `drl_decisions_total{limit,algorithm,outcome}` where outcome is `allowed`, `denied`, `fail_open`, or `fail_closed`, and `drl_check_duration_seconds{source}`. Labels come only from developer-defined limit names, never from client input. Observer exceptions are logged and never affect requests.

## Deployment topology

nginx load-balances N app replicas, each running the middleware in process. All replicas share one Redis, which holds all counters. Prometheus scrapes each replica directly (Docker DNS service discovery) plus `redis_exporter`, and Grafana provisions the dashboard from `deploy/grafana/dashboards/dashboard.json`. Redis runs with `volatile-lru` so only keys with a TTL can be evicted.

## Scaling notes

- **Python:** one process handles a limited request rate, so scale with replicas and one worker per container.
- **Redis:** each check is one round trip and one script execution. A single node is the ceiling until you shard.
- **Hot keys:** all traffic for one key serializes on one Redis key, whatever the cluster size. Benchmark both many-key and hot-key workloads.
- **Cluster:** multi-limit checks need one hash slot, so keys share a node. Throughput scaling would need client-side sharding by identity, which is not implemented.
