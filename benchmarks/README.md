# Benchmarks

Two things are measured separately, because mixing them is the most common benchmarking mistake.

| Measurement | Tool | What it tells you |
|---|---|---|
| Library decisions per second | `python benchmarks/decisions.py` | Cost of the limiter and Redis alone, from one client process |
| End-to-end HTTP requests per second | k6 through nginx | Cost of the whole stack |

All raw output, logs and dashboard screenshots are in [`results/`](results/).

## Environment

| Item | Value |
|---|---|
| Date | 7 December 2026 |
| Region | AWS ap-southeast-2 (Sydney) |
| Host A (system under test) | App replicas, nginx, Redis, Prometheus and Grafana on one machine: 2 vCPU (Intel Xeon Platinum 8488C), 3.7 GiB RAM |
| Host B (load generator) | k6 on a separate instance in the same region, reaching host A over its private network address |
| Software | Python 3.14 (`python:3.14-slim`), Redis 7.4.12, nginx 1.27, k6 0.55.0, Docker 29.1.3, Prometheus 2.55.1, Grafana 11.4.0 |
| App | 4 replicas (`APP_REPLICAS=4`), 1 uvicorn worker each |
| Redis config | `maxmemory 256mb`, `volatile-lru`, no persistence |
| Commit | `ef1cbf8b38a7a3a1001244dc55761ffc332b99e3` |

Every request to `/api/items` runs **three limits in one atomic check**: `per_key` (sliding window counter), `per_ip` (GCRA) and `global` (fixed window). The example rates are set high on purpose so that no request is denied during load tests.

k6 settings: constant arrival rate for 60 s, 10,000 distinct keys, thresholds `p95 < 50 ms`, `p99 < 100 ms` and `failed < 0.1%`.

## Results

### End-to-end (k6 through nginx)

| Scenario | Target | Achieved | p50 | p95 | p99 | Errors | Threshold met |
|---|---|---|---|---|---|---|---|
| many_keys | 300/s | 300/s | 1.46 ms | 3.03 ms | n/r | 0% | yes |
| many_keys | 600/s | 600/s | 1.24 ms | 3.71 ms | n/r | 0% | yes |
| many_keys, first run | 1,000/s | 1,000/s | 1.20 ms | 8.31 ms | n/r | 0% | yes |
| **many_keys, 3 runs (median)** | **1,000/s** | **1,000/s** | **1.20 ms** | **7.91 ms** | **20.98 ms** | **0%** | **yes, all 3 runs** |
| many_keys, earlier run | 1,200/s | 1,200/s | 2.15 ms | 31.77 ms | 78.56 ms | 0% | yes |
| many_keys, run 1 (warm-up, excluded from the median) | 1,200/s | 1,200/s | 1.31 ms | 10.91 ms | 32.96 ms | 0% | yes |
| many_keys, runs 2-4 (median) | 1,200/s | 1,199/s | 1.52 ms | 83.00 ms | 214.09 ms | 0% | **no** |
| many_keys | 1,300/s | 1,300/s | 2.48 ms | 69.16 ms | 154.39 ms | 0% | no |
| many_keys | 1,500/s | 1,496/s | 4.16 ms | 136.69 ms | n/r | 0% | no |
| many_keys (overload) | 5,000/s | 1,235/s | 102.75 ms | 5.55 s | n/r | 6.43% | no |
| hot_key (single key) | 1,200/s | 1,200/s | 1.42 ms | 25.91 ms | 82.35 ms | 0% | yes |
| many_keys, 1 replica | 1,200/s | 1,200/s | 1.86 ms | 26.72 ms | 82.97 ms | 0% | yes |

`n/r` means the percentile was not recorded in that run's summary.

**Reading the table**

- Up to 1,000 req/s the stack is comfortably inside the thresholds, and the three repeat runs agree within a few percent.
- At 1,200 req/s the median latency is still about 1.5 ms, but the tail (p95 and p99) grows and misses the p95 target in runs 2-4.
- Under overload (5,000 req/s offered) throughput plateaus at about 1,235 req/s and 188,816 iterations are dropped.
- Latency at 1,200 req/s varied noticeably between runs, so treat the tail figures there as indicative.

### Library only (`decisions.py`, one Python process, concurrency 256)

| Workload | Decisions/s | p50 | p95 | p99 |
|---|---|---|---|---|
| 10,000 keys, run 1 | 8,034 | 26.96 ms | 61.43 ms | 87.53 ms |
| 10,000 keys, run 2 | 8,157 | 26.60 ms | 54.52 ms | 64.62 ms |
| hot key, run 1 | 8,152 | 26.41 ms | 56.01 ms | 67.02 ms |
| hot key, run 2 | 8,334 | 25.95 ms | 54.19 ms | 70.64 ms |

With 256 checks in flight, 256 / 8,150 is roughly 31 ms, so these latencies are queueing inside one Python client process. They are **not** Redis latency, and this figure shows what one client process can drive, not Redis's limit. A hot key was no slower than many keys.

### Redis outage (500 req/s for 180 s, Redis stopped for about 60 s)

| Policy | Failed requests | p99 | Breaker | Outcome |
|---|---|---|---|---|
| `allow` (fail-open) | 0% | 6.66 ms | opened on the replicas, then probed Redis every 3 s | traffic continued without limiting |
| `deny` (fail-closed) | 35.1% (31,592 of 90,000 returned 503) | 5.47 ms | opened on all 4 replicas within 10 ms, at 08:40:35 UTC | 503s for about 63 s |

In the `deny` run the breaker closed on all four replicas at 08:41:38 UTC. The last failed probe was at 08:41:35, and probes run every 3 s, so recovery after Redis returned took at most 3 s. The failed requests match the outage: 500 req/s multiplied by about 63 s is roughly 31,600.

The `deny` run uses the global `on_error: deny` policy. An earlier deny attempt was mistimed (its breaker log was empty and the failure count did not match an outage), so it was discarded and repeated. The results above are from the repeat.

### Proof of real 429 responses

Seven `POST /login` requests in a row returned `200` five times, then `429` twice, as configured (5 per minute per client IP). See `results/B/login_429_proof.txt`.

### Dashboard screenshots

![Decisions, latency and degraded decisions during the deny outage](results/screenshots/outage_deny_dashboard.png)

![Replicas, Redis commands and memory during the test](results/screenshots/redis_and_replicas.png)

Redis memory drops after the restart because Redis runs without persistence, so counters reset. Redis commands per second are about ten times the decisions per second, because each decision runs several Redis commands inside one Lua script.

## Not run

| Scenario | Reason |
|---|---|
| `flood.js`, `spike.js` | The default per-key limit (100,000/min) is far above what this setup can send, so they would not produce meaningful results |
| 2-replica scaling | Only 1 and 4 replicas were measured |

## Findings and limits

- **Scaling:** 1 replica (p95 26.7 ms, p99 83 ms) did no worse than 4 replicas (median p95 83 ms, p99 214 ms) at 1,200 req/s. The replicas share the same two cores, so adding replicas gave no gain on this machine. This is one run per setting, so treat it as indicative.
- **Bottleneck:** not identified. During the 1,300 req/s run the highest CPU use was about 60% of one core for an app container, about 15% for Redis and about 19% for nginx, and the load generator was mostly idle. Sampling every few seconds can miss short spikes.
- **Hot key vs many keys:** no difference was visible, because every `/api/items` request also touches the shared `global` key.
- **Not production capacity:** app, nginx, Redis, Prometheus and Grafana share one 2-vCPU machine.
- **Simulated outage:** the outage was created with `docker compose stop redis`, so connections were refused immediately. A hung or partitioned Redis would cost up to the 0.25 s timeout per request until the breaker opens.

## Run it yourself

```
python benchmarks/decisions.py --url redis://HOST:6379/0 --concurrency 256
python benchmarks/decisions.py --url redis://HOST:6379/0 --concurrency 256 --hot

docker compose up -d --build
RATE=5000 DURATION=60s docker compose --profile bench run --rm k6 run /scripts/many_keys.js
RATE=5000 docker compose --profile bench run --rm k6 run /scripts/hot_key.js
RATE=20000 docker compose --profile bench run --rm k6 run /scripts/spike.js
docker compose --profile bench run --rm k6 run /scripts/flood.js
```

For serious runs, point k6 at the stack from another machine: `k6 run -e BASE_URL=http://TARGET:8080 -e RATE=20000 benchmarks/k6/many_keys.js`. Raise `IP_RATE` and `IP_BURST` (see `examples/rules.yaml`) so the per-IP limit does not throttle a single load generator.

## Scenarios

| Script | Question it answers |
|---|---|
| `many_keys.js` | Throughput and latency when load spreads over many keys |
| `hot_key.js` | What happens when one key takes all the traffic |
| `spike.js` | How the stack behaves through a sudden tenfold ramp |
| `flood.js` | Whether one abusive key hurts everyone else (victim p99 threshold) |

## Rules for honest numbers

1. Run the load generator on a different machine from the system under test.
2. Record the hardware and versions before the first run.
3. Run each scenario at least three times and report the median. Discard a warm-up run, and say so.
4. Report the achieved rate and the latency percentiles at that rate, not the rate you asked for.
5. Test many keys and a single hot key. They stress different things.
6. Watch Redis CPU, app CPU and the load generator's CPU. Whichever hits 100% first is the bottleneck.
7. Do not claim a number you did not measure.
8. Exclude a run only if the experiment itself was faulty, never because the result looked bad.

## Questions answered

- **Which resource saturated first?** Not identified; see Findings and limits.
- **How much latency does the limiter add?** The median end-to-end latency was about 1.2 ms at 1,000 req/s, including nginx, the app and three limit checks in one Redis call.
- **What would double throughput?** Move Redis and nginx off the app host, add vCPUs, then measure again.
- **How does the hot-key result differ from many keys?** It did not, for the reason given above.