import argparse
import asyncio
import json
import random
import statistics
import time

from distributed_rate_limiter import GCRA, Limit, RateLimiter


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="redis://localhost:6379/0")
    p.add_argument("--total", type=int, default=200_000)
    p.add_argument("--concurrency", type=int, default=256)
    p.add_argument("--keys", type=int, default=10_000)
    p.add_argument("--hot", action="store_true")
    a = p.parse_args()
    limit = Limit("bench", GCRA("1000000/s", burst=1_000_000))
    latencies: list[float] = []
    pending = iter(range(a.total))
    async with RateLimiter.from_url(a.url, prefix="bench", timeout=1.0, redis_options={"max_connections": a.concurrency}) as limiter:
        async def worker() -> None:
            for _ in pending:
                key = "hot" if a.hot else f"k{random.randrange(a.keys)}"
                t = time.perf_counter()
                await limiter.check(key, limit)
                latencies.append(time.perf_counter() - t)

        start = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(a.concurrency)))
        elapsed = time.perf_counter() - start
    q = statistics.quantiles(latencies, n=100)
    print(json.dumps({
        "decisions_per_s": round(a.total / elapsed), "p50_ms": round(q[49] * 1000, 3), "p95_ms": round(q[94] * 1000, 3),
        "p99_ms": round(q[98] * 1000, 3), "concurrency": a.concurrency, "workload": "hot_key" if a.hot else f"{a.keys}_keys",
    }))


asyncio.run(main())
