"""
The three rate-limiting algorithms, each implemented as a Lua script.

WHY LUA?
Redis runs a Lua script atomically: no other command can run in the middle of it.
If we did "GET count -> compare in Python -> INCR" from Python instead, two requests
arriving at the same moment could both read count=9 and both be allowed (a race
condition). With Lua, the read-check-write happens as ONE indivisible step, which is
what makes the limiter correct when many app replicas share one Redis.

WHY redis.call('TIME')?
Every replica's clock is slightly different. Asking Redis for the time means all
replicas agree on "now".

Every script returns three integers: {allowed (1/0), remaining, retry_after_ms}.
"""
from dataclasses import dataclass

import redis.asyncio as aioredis

# ---------------------------------------------------------------- fixed window
# Count requests in a window that starts at the first request, resets when the key expires.
# Cheapest option (1 key, 1 counter) but allows bursts at window boundaries
# (e.g. 100 at 0:59 and another 100 at 1:00 = 200 in two seconds).
FIXED_WINDOW = """
local limit  = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local cost   = tonumber(ARGV[3])

local current = redis.call('INCRBY', KEYS[1], cost)
if current == cost then
  redis.call('PEXPIRE', KEYS[1], window)
end
local ttl = redis.call('PTTL', KEYS[1])
if ttl < 0 then            -- safety net: key somehow has no expiry
  redis.call('PEXPIRE', KEYS[1], window)
  ttl = window
end

if current > limit then
  return {0, 0, ttl}
end
return {1, limit - current, 0}
"""

# -------------------------------------------------------------- sliding window
# Keep a timestamp for every accepted request in a sorted set; drop the ones older than
# the window; count the rest. Exact (no boundary burst) but uses O(limit) memory per client.
SLIDING_WINDOW_LOG = """
local limit  = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local member = ARGV[3]          -- unique id so two requests in the same ms don't collide

local t   = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
local count = redis.call('ZCARD', KEYS[1])

if count < limit then
  redis.call('ZADD', KEYS[1], now, member)
  redis.call('PEXPIRE', KEYS[1], window)
  return {1, limit - count - 1, 0}
end

-- Blocked: the oldest entry tells us when a slot frees up.
local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
local retry = tonumber(oldest[2]) + window - now
if retry < 1 then retry = 1 end
return {0, 0, retry}
"""

# ---------------------------------------------------------------- token bucket
# A bucket holds up to `capacity` tokens and refills at `refill_rate` tokens/second.
# Each request spends `cost` tokens. Allows controlled bursts (up to capacity) while
# enforcing a long-run average rate. This is what most APIs use (Stripe, AWS, etc).
TOKEN_BUCKET = """
local capacity = tonumber(ARGV[1])
local rate     = tonumber(ARGV[2])   -- tokens per second
local cost     = tonumber(ARGV[3])

local t   = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

local data   = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts     = tonumber(data[2])
if tokens == nil then
  tokens = capacity
  ts = now
end

-- Refill based on elapsed time, never above capacity.
local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + (elapsed * rate / 1000))

local allowed = 0
local retry = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry = math.ceil((cost - tokens) / rate * 1000)
end

redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', now)
-- Expire an idle bucket after it would have fully refilled (saves memory).
redis.call('PEXPIRE', KEYS[1], math.ceil(capacity / rate * 1000) + 1000)
return {allowed, math.floor(tokens), retry}
"""


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_ms: int


class Limiter:
    """Wraps the Lua scripts. One instance per process; Redis connection is pooled."""

    def __init__(self, client: aioredis.Redis):
        self.client = client
        # register_script uploads the script once and calls it by SHA afterwards (fast).
        self._fixed = client.register_script(FIXED_WINDOW)
        self._sliding = client.register_script(SLIDING_WINDOW_LOG)
        self._bucket = client.register_script(TOKEN_BUCKET)

    async def fixed_window(self, key: str, limit: int, window_ms: int, cost: int = 1) -> Decision:
        allowed, remaining, retry = await self._fixed(keys=[key], args=[limit, window_ms, cost])
        return Decision(bool(allowed), limit, remaining, retry)

    async def sliding_window(self, key: str, limit: int, window_ms: int, member: str) -> Decision:
        allowed, remaining, retry = await self._sliding(keys=[key], args=[limit, window_ms, member])
        return Decision(bool(allowed), limit, remaining, retry)

    async def token_bucket(
        self, key: str, capacity: int, refill_per_sec: float, cost: int = 1
    ) -> Decision:
        allowed, remaining, retry = await self._bucket(
            keys=[key], args=[capacity, refill_per_sec, cost]
        )
        return Decision(bool(allowed), capacity, remaining, retry)
