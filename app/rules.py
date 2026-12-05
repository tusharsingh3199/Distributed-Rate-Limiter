"""
Rules = "how strict should we be for this kind of client?"

Rules live in Redis (hash `rl:rules`), so you can change limits at runtime through the
admin API WITHOUT redeploying. Each replica caches them locally for a few seconds so we
don't hit Redis for rules on every request.
"""
import json
import time
from typing import Literal

import redis.asyncio as aioredis
from pydantic import BaseModel, Field

RULES_KEY = "rl:rules"       # hash: tier -> JSON rule
APIKEYS_KEY = "rl:apikeys"   # hash: api_key -> tier


class Rule(BaseModel):
    algorithm: Literal["fixed_window", "sliding_window", "token_bucket"]
    # fixed_window / sliding_window: `limit` requests per `window_seconds`
    limit: int = Field(gt=0, default=100)
    window_seconds: float = Field(gt=0, default=60)
    # token_bucket: bucket holds `limit` tokens, refills at `refill_per_sec`
    refill_per_sec: float = Field(gt=0, default=1.0)


DEFAULT_RULES: dict[str, Rule] = {
    "anonymous": Rule(algorithm="fixed_window", limit=20, window_seconds=60),
    "free": Rule(algorithm="sliding_window", limit=60, window_seconds=60),
    "pro": Rule(algorithm="token_bucket", limit=200, refill_per_sec=50),
}


class RuleStore:
    def __init__(self, client: aioredis.Redis, cache_ttl: float):
        self.client = client
        self.cache_ttl = cache_ttl
        self._cache: dict[str, Rule] = dict(DEFAULT_RULES)
        self._loaded_at = 0.0

    async def _refresh(self) -> None:
        if time.monotonic() - self._loaded_at < self.cache_ttl:
            return
        raw = await self.client.hgetall(RULES_KEY)
        rules = dict(DEFAULT_RULES)
        for tier, blob in raw.items():
            rules[tier] = Rule.model_validate(json.loads(blob))
        self._cache = rules
        self._loaded_at = time.monotonic()

    async def get_rule(self, tier: str) -> Rule:
        try:
            await self._refresh()
        except Exception:
            pass  # Redis problem: keep serving from the last known rules
        return self._cache.get(tier) or self._cache["anonymous"]

    async def tier_for_key(self, api_key: str) -> str:
        tier = await self.client.hget(APIKEYS_KEY, api_key)
        return tier if tier in self._cache else "free"

    async def set_rule(self, tier: str, rule: Rule) -> None:
        await self.client.hset(RULES_KEY, tier, rule.model_dump_json())
        self._loaded_at = 0.0  # force refresh on this replica; others pick it up within the TTL

    async def set_key_tier(self, api_key: str, tier: str) -> None:
        await self.client.hset(APIKEYS_KEY, api_key, tier)
