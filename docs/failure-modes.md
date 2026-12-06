# Failure modes

| Event | What distributed_rate_limiter does | How to see it |
|---|---|---|
| Redis unreachable | `on_error` policy: `allow` returns `fail_open`, `deny` returns `fail_closed` (HTTP 503) | `drl_decisions_total{outcome=~"fail_.*"}`, alerts `DrlFailOpen`, `DrlFailClosed` |
| Redis slow (over `timeout`, default 0.1 s) | Treated as an outage for that call and counted by the breaker | p99 panel, alert `DrlSlowChecks` |
| Connection setup slower than `timeout` (new connections after a deploy or restart) | The timeout covers connecting as well as running the script, so this is treated as an outage and the failure policy applies | `fail_open` outcomes right after a restart |
| Repeated failures | Circuit breaker opens, skips Redis for `reset_timeout`, then probes once | `distributed_rate_limiter.breaker` warning log |
| Script or protocol error (for example `WRONGTYPE` from a foreign key) | Raised to the caller, never fail-open | Application errors and logs |
| Redis restarts without persistence | Counters reset, so clients get a fresh quota | `redis_uptime_in_seconds` drop |
| Redis failover | Asynchronous replication can lose recent writes, so brief over-admission | Redis exporter, failover events |
| Eviction under `maxmemory` | With `allkeys-*` policies, limiter keys can vanish and reset limits | `redis_evicted_keys_total`; use `volatile-lru` or `noeviction` |
| Timed-out check that still ran | Quota is spent, the answer is lost | Rare; size `timeout` above normal p99 |
| Required key missing (for example no API key header) | Middleware returns 400 | Application logs |
| Invalid config | `ConfigError` at startup with the path of the bad field | `drl validate rules.yaml` in CI |

## Choosing a policy

- **`allow`:** availability first. During an outage limits are not enforced, so pair with alerts.
- **`deny`:** protection first. Use for logins and other abuse-sensitive paths. The response is 503, not 429, so clients do not treat it as quota exhaustion.
- **Per limit:** `Limit(..., on_error="deny")` overrides the limiter default. If any limit in a check says `deny`, the whole check is `fail_closed`.

## Things to remember

- Breaker state is per process. With four replicas, each opens on its own.
- Degraded decisions carry no rate limit headers.
- No local fallback limiter is included. During an outage you either allow or deny; a per-process approximation would allow N times the intended rate across N replicas.
- `timeout` covers connecting as well as running the script. A burst of new connections can exceed a tight timeout and trigger the failure policy, so start at 0.25 s and watch `fail_open` outcomes.