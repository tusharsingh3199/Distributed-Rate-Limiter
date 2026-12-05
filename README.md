# Distributed Rate Limiter

A rate-limiting service built with FastAPI + Redis (Lua), fronted by nginx, deployed with Docker Compose,
tested in GitHub Actions, and monitored with Prometheus + Grafana.

```
 client ──► nginx (Layer 1: coarse per-IP limit, load balancer)
              ├──► app replica 1 ─┐
              └──► app replica 2 ─┴──► Redis (shared state, atomic Lua scripts)
 Prometheus ──scrapes──► every replica's /metrics ──► Grafana dashboards
```

**Two layers on purpose.** nginx drops obvious floods cheaply (no Redis call). The app applies
fine-grained, per-API-key rules that stay correct across replicas because the counters live in Redis.

## Features
- 3 algorithms: **fixed window**, **sliding window (log)**, **token bucket**; all atomic via Lua
- Per-tier rules stored in Redis; **change limits at runtime** through `PUT /admin/rules/{tier}`
- Works as middleware (`/api/*`) **and** as a standalone service (`POST /v1/check`)
- Correct HTTP behaviour: `429`, `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`
- **Fail-open / fail-closed** policy when Redis is down (`RL_FAIL_MODE`)
- Prometheus metrics: decisions by tier/algorithm, decision latency histogram, Redis errors

## Run it
```bash
docker compose up --build --scale app=2      # API on :8080, Prometheus :9090, Grafana :3000
curl -i localhost:8080/api/hello             # repeat 21+ times -> 429
```

Local development (no Docker):
```bash
pip install -r requirements-dev.txt
redis-server --daemonize yes
pytest -q                                    # 22 tests, needs Redis on localhost:6379
python -m scripts.race_demo                  # naive limiter vs Lua limiter
uvicorn app.main:app --reload
```

## API
| Endpoint | Purpose |
|---|---|
| `GET /api/hello` | Demo protected route. `X-API-Key` header selects the tier; no key = `anonymous` (by IP) |
| `POST /v1/check` | Standalone mode: `{"identifier":"user-1","tier":"free","cost":1}` -> 200 or 429 |
| `PUT /admin/rules/{tier}` | Change a rule live. Header `X-Admin-Token`. Body e.g. `{"algorithm":"token_bucket","limit":100,"refill_per_sec":20}` |
| `PUT /admin/keys/{key}?tier=pro` | Assign an API key to a tier |
| `GET /health`, `GET /metrics` | Ops endpoints (`/metrics` is blocked at nginx) |

## Choosing an algorithm
| | Memory per client | Allows bursts? | Accuracy | Use when |
|---|---|---|---|---|
| Fixed window | O(1) | Yes, up to 2x at window edges | Low | Cheap and simple limits |
| Sliding window log | O(limit) | No | Exact | Strict limits, small limits |
| Token bucket | O(1) | Yes, up to capacity | High | Public APIs: burst-friendly, steady average |

## Grafana panels (Prometheus queries)
- Requests/sec by decision: `sum by (decision) (rate(rl_requests_total[1m]))`
- Block ratio: `sum(rate(rl_requests_total{decision="blocked"}[1m])) / sum(rate(rl_requests_total[1m]))`
- p99 decision latency: `histogram_quantile(0.99, sum by (le) (rate(rl_check_seconds_bucket[1m])))`
- Redis errors: `sum(rate(rl_redis_errors_total[1m]))`

## Load test
```bash
pip install -r requirements-dev.txt
locust -f loadtest/locustfile.py --host http://localhost:8080 --headless -u 200 -r 50 -t 60s
```
Record for your own README: requests/sec, p50/p95/p99, % blocked, Redis CPU. Then break things on purpose:
`docker compose stop redis` (does fail-open work? what does the dashboard show?), `docker kill` a replica.

## Results (fill in with YOUR measurements)
| Test | Result |
|---|---|
| Sustained throughput (2 replicas) | _ req/s |
| p99 added latency from limiter | _ ms |
| 200 concurrent requests, limit 50 | exactly 50 allowed (see `tests/`) |
| Redis killed during load | _ (fail-open: ...) |

## Design decisions and trade-offs
- **Why Lua?** Check-and-update must be one atomic step, otherwise concurrent requests overshoot the limit
  (`scripts/race_demo.py` shows 500/500 allowed against a limit of 50 without it).
- **Why Redis `TIME`?** Replica clocks drift; Redis gives every replica the same "now".
- **Fail open vs closed:** open protects availability (a Redis outage must not take down the API) but briefly
  removes protection; closed protects the backend but turns a Redis outage into a full outage. Default: open.
- **Known limits / next steps:** single Redis is a single point of failure (add Redis Sentinel/Cluster, hash-tag keys);
  per-request Redis round trip adds ~1 ms (add a local pre-filter or batch tokens per replica);
  admin API needs real auth beyond a shared token.
