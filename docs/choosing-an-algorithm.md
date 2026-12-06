# Choosing an algorithm

Every limit has a name and one algorithm. Different limits in the same check can use different algorithms.

## Summary

| | Fixed window | Sliding window counter | GCRA |
|---|---|---|---|
| Redis state | hash: window id, count | hash: window id, current, previous | one string: theoretical arrival time |
| Memory per key | small | small | smallest |
| Burst behavior | up to 2x `limit` across a window boundary | bounded, approximate | up to `burst`, then evenly spaced |
| Accuracy | exact within an aligned window | approximate | exact for rate plus burst |
| `retry_after` | time until the next window | estimated | exact |
| `cost` allowed up to | `limit` | `limit` | `burst` |

## Fixed window

Time is cut into aligned windows (`floor(now / window)`). Each window has a counter that resets when the next one starts.

- **Strength:** cheapest and easiest to explain. Good for quotas where a boundary burst is acceptable (daily caps, monthly plans).
- **Weakness:** a client can send `limit` requests just before a boundary and `limit` more just after, so up to 2x in a short span.
- **Parameters:** `FixedWindow("100/min")`.

## Sliding window counter

Keeps the current and previous window counts and estimates the rolling count as `previous * (1 - elapsed fraction) + current`.

- **Strength:** removes most of the boundary burst without storing every request. Good default for login and abuse limits.
- **Weakness:** it assumes the previous window's traffic was evenly spread. Bursty traffic can be slightly over- or under-admitted.
- **Parameters:** `SlidingWindowCounter("5/min")`.

## GCRA (generic cell rate algorithm)

Stores a single timestamp, the theoretical arrival time (TAT). Each request pushes the TAT forward by `window / limit`. A request is allowed if it would not run more than `burst` intervals ahead of the clock.

- **Strength:** one number per key, exact `retry_after`, steady pacing after the burst is spent. For the same rate and burst it admits essentially the same traffic as a token bucket, which is why no separate token bucket is provided.
- **Weakness:** the model (rate plus burst) is less intuitive than "N per minute".
- **Parameters:** `GCRA("100/min", burst=20)`. `burst` defaults to the rate's `limit`. `remaining` is how many more requests would be admitted right now.

## Picking one

| Situation | Use |
|---|---|
| Login, password reset, OTP | `SlidingWindowCounter`, `on_error="deny"` |
| Public API, per API key | `GCRA` with a modest `burst` |
| Daily or monthly quota | `FixedWindow` |
| Expensive endpoints with variable weight | `GCRA` with `cost` |
| Global safety net | `FixedWindow` or `GCRA` on the `global` key |

## Cost

`check(key, limit, cost=n)` spends `n` units at once. `cost` must be at least 1 and at most the limit's capacity (`limit` for the window algorithms, `burst` for GCRA); otherwise `InvalidCostError` is raised.

## Multiple limits in one check

`check_many` evaluates every limit first and commits only if all pass. On denial, the decision names the limit with the longest wait. On success, it names the limit with the least remaining quota. Each (limit name, key) pair may appear once per check.

## Not provided

- **Sliding window log:** exact, but memory grows with `limit` per key. A good first contribution (see [CONTRIBUTING](../CONTRIBUTING.md)).
- **Token bucket and leaky bucket:** GCRA covers both for rate-limiting purposes.
