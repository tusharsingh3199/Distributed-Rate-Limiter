"""
Why we need atomic scripts: compare a NAIVE limiter with the Lua one.

Run:  python -m scripts.race_demo
Expected: naive lets MANY more than 50 through; Lua lets exactly 50 through.
"""
import asyncio

import redis.asyncio as aioredis

from app.limiter import Limiter

LIMIT, REQUESTS = 50, 500


async def naive_check(r: aioredis.Redis, key: str) -> bool:
    count = int(await r.get(key) or 0)      # 1. read
    if count < LIMIT:                       # 2. decide (other requests can sneak in here!)
        await r.incr(key)                   # 3. write
        return True
    return False


async def main() -> None:
    r = aioredis.from_url("redis://localhost:6379/15", decode_responses=True)
    await r.flushdb()

    naive = await asyncio.gather(*(naive_check(r, "naive") for _ in range(REQUESTS)))
    print(f"NAIVE  : limit={LIMIT}, concurrent requests={REQUESTS}, allowed={sum(naive)}")

    limiter = Limiter(r)
    safe = await asyncio.gather(
        *(limiter.fixed_window("safe", LIMIT, 60_000) for _ in range(REQUESTS))
    )
    print(f"LUA    : limit={LIMIT}, concurrent requests={REQUESTS}, allowed={sum(d.allowed for d in safe)}")

    await r.flushdb()
    await r.aclose()


if __name__ == "__main__":
    asyncio.run(main())
