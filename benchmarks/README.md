# Benchmarks

Measure two things separately. Mixing them is the most common benchmarking mistake.

| Measurement | Tool | What it tells you |
|---|---|---|
| Library decisions per second | `python benchmarks/decisions.py` | Cost of the limiter and Redis alone |
| End-to-end HTTP requests per second | k6 through nginx | Cost of the whole stack |

## Rules for honest numbers

1. Run the load generator on a **different machine** from the system under test.
2. Record the hardware and versions in the table below before the first run.
3. Run each scenario at least three times and report the median. Discard a warm-up run.
4. Report the **achieved** rate and the latency percentiles at that rate, not the rate you asked for.
5. Test **many keys** and a **single hot key**. They stress different things.
6. Watch Redis CPU, app CPU, and the load generator's CPU. Whichever hits 100% first is the bottleneck.
7. Do not claim a number you did not measure.

## Run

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
| `hot_key.js` | What happens when one key takes all the traffic, and most requests are denied |
| `spike.js` | How the stack behaves through a sudden tenfold ramp |
| `flood.js` | Whether one abusive key hurts everyone else (victim p99 threshold) |

## Environment (fill in)

| Item | Value |
|---|---|
| App host (CPU, RAM, cloud instance type) | |
| Redis host | |
| Load generator host | |
| Network between hosts | |
| Python, Redis, nginx versions | |
| App replicas, workers per replica | |
| Redis config (maxmemory, policy) | |
| Commit hash | |

## Results (fill in)

| Scenario | Target rate | Achieved req/s | p50 | p95 | p99 | Error rate | Denied % | Bottleneck |
|---|---|---|---|---|---|---|---|---|
| decisions.py, 10k keys | n/a | | | | | n/a | n/a | |
| decisions.py, hot key | n/a | | | | | n/a | n/a | |
| many_keys | | | | | | | | |
| hot_key | | | | | | | | |
| spike (peak) | | | | | | | | |
| flood (victims) | | | | | | | | |

## Redis outage experiment (fill in)

Stop Redis during `many_keys` and record what the dashboard shows, how fast the breaker opens, the p99 during the outage, and how long recovery takes with `on_error: allow` and with `deny`.

## Questions to answer in your write-up

- Which resource saturated first, and how do you know?
- How much latency does the limiter add at the achieved rate?
- What would you change to double throughput?
- How does the hot-key result differ from many keys, and why?
