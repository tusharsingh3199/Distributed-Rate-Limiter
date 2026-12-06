# Configuration reference

`load_config(path)` reads YAML, substitutes `${VAR}` and `${VAR:-default}` from the environment before parsing, and rejects unknown keys with the path of the offending field.

## Top level

| Key | Default | Meaning |
|---|---|---|
| `redis.url` | `redis://localhost:6379/0` | Use `rediss://` for TLS |
| `prefix` | `drl` | Key prefix; no whitespace. Use a hash tag such as `"{app}"` for Redis Cluster |
| `on_error` | `allow` | Default outage policy: `allow` or `deny` |
| `timeout` | `0.1` | Seconds per Redis call |
| `trusted_proxies` | `[]` | CIDRs whose `X-Forwarded-For` is trusted |
| `breaker` | enabled, 5 failures, 5 s | `{enabled, failure_threshold, reset_timeout}` |
| `limits` | `{}` | Named limits |
| `rules` | `[]` | Request matching rules |

## Limits

```yaml
limits:
  name:
    algorithm: fixed_window | sliding_window_counter | gcra
    rate: 100/min
    burst: 20
    on_error: deny
```

`rate` accepts `N/unit` or `N/Munit` (`5/30s`). Units: `ms`, `s`, `m`/`min`, `h`/`hour`, `d`/`day`. `burst` is valid only for `gcra`. `on_error` is optional and overrides the default.

## Rules

```yaml
rules:
  - name: api
    match: {path: "/api/*", methods: [GET, POST]}
    checks:
      - {limit: per_key, key: "header:X-API-Key", required: true}
      - {limit: per_ip, key: ip}
```

- `match.path` is a glob (default `*`); `methods` is optional.
- Every matching rule contributes its checks. They are evaluated together in one atomic call.
- Identical (limit, key) pairs are de-duplicated.
- `required: true` returns 400 when the key cannot be derived (for example a missing header).

## Key specs

| Spec | Identity |
|---|---|
| `ip` | Client IP (IPv6 grouped by /64), honoring `trusted_proxies` |
| `header:<Name>` | Hash of the header value; skipped if absent |
| `path` | Hash of the request path |
| `global` | One shared key |

## Server environment

| Variable | Meaning |
|---|---|
| `DRL_CONFIG` | Path to the YAML file (set by `drl serve --config`) |
| `DRL_TOKENS` | Comma-separated bearer tokens, each at least 16 characters |
| `DRL_METRICS` | `1` to expose `/metrics` |

CLI: `drl validate FILE`, `drl serve --config FILE [--host H] [--port P] [--workers N]`. Keep `--workers 1` if you scrape Prometheus metrics, and scale with replicas.
