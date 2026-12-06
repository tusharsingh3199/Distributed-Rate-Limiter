# Security policy

## Supported versions

Only the latest released minor version receives security fixes.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's **Report a vulnerability** button on the repository's Security tab (private vulnerability reporting). Include the version, a description, and a minimal reproduction. You will get an acknowledgement and a fix or mitigation plan as soon as the maintainer can.

## Scope

In scope: bypassing a configured limit, spending another client's quota, authentication flaws in the standalone server, denial of service through unbounded memory or metric growth, and unsafe config parsing.

## Hardening checklist for deployments

- Use `rediss://` and Redis authentication; keep Redis off public networks.
- Generate `DRL_TOKENS` randomly (16+ characters), store them in a secret manager, and serve `/v1/check` only over TLS.
- Do not expose `/metrics` publicly.
- Set `trusted_proxies` to your real proxy ranges. Without it, `X-Forwarded-For` is ignored.
- Pair every `header:` or `path` key with an `ip` check in the same rule, because clients control those values.
- Use `on_error: deny` for abuse-sensitive limits such as logins.
- Run Redis with `volatile-lru` or `noeviction`, and alert on `fail_open` outcomes.
