import hashlib
import time
from typing import Literal

import redis.asyncio as aioredis
from pydantic import BaseModel, Field

RULES_KEY = "rl:rules"       # hash: tier -> JSON rule
APIKEYS_KEY = "rl:apikeys"   # hash: key hash -> tier


class Rule(BaseModel):
    algorithm: Literal["fixed_window", "sliding_window", "token_bucket"]
    limit: int = Field(gt=0, default=100)
    window_seconds: float = Field(ge=0.01, default=60)   # min 10 ms: 0 would disable the limit
    refill_per_sec: float = Field(gt=0, default=1.0)


DEFAULT_RULES: dict[str, Rule] = {
    "anonymous": Rule(algorithm="fixed_window", limit=20, window_seconds=60),
    "free": Rule(algorithm="sliding_window", limit=60, window_seconds=60),
    "pro": Rule(algorithm="token_bucket", limit=200, refill_per_sec=50),
}


def hash_key(api_key: str) -> str:
    """Never put raw client input in a Redis key: it could be huge."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:32]


class RuleStore:
    def __init__(self, client: aioredis.Redis, cache_ttl: float):
        self.client = client
        self.cache_ttl = cache_ttl
        self._cache: dict[str, Rule] = dict(DEFAULT_RULES)
        self._loaded_at = 0.0

    async def _refresh(self) -> None:
        if time.monotonic() - self._loaded_at < self.cache_ttl:
            return
        # Set the timestamp BEFORE the call: if Redis is down we wait a full TTL
        # before trying again, instead of paying a timeout on every request.
        self._loaded_at = time.monotonic()
        raw = await self.client.hgetall(RULES_KEY)
        rules = dict(DEFAULT_RULES)
        for tier, blob in raw.items():
            rules[tier] = Rule.model_validate_json(blob)
        self._cache = rules

    async def get_rule(self, tier: str) -> tuple[str, Rule]:
        """Returns (known_tier_name, rule). Unknown tiers fall back to 'anonymous'."""
        try:
            await self._refresh()
        except Exception:
            pass                       # keep serving from the last known rules
        if tier not in self._cache:
            tier = "anonymous"
        return tier, self._cache[tier]

    async def tier_for_key(self, api_key: str) -> str | None:
        """Tier for a REGISTERED key, or None. Unknown keys get no special treatment."""
        try:
            tier = await self.client.hget(APIKEYS_KEY, hash_key(api_key))
        except Exception:
            return None                # Redis down: treat as anonymous
        return tier if tier in self._cache else None

    async def set_rule(self, tier: str, rule: Rule) -> None:
        await self.client.hset(RULES_KEY, tier, rule.model_dump_json())
        self._loaded_at = 0.0          # this replica reloads immediately

    async def set_key_tier(self, api_key: str, tier: str) -> None:
        await self.client.hset(APIKEYS_KEY, hash_key(api_key), tier)