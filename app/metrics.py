"""Prometheus metrics. Exposed at GET /metrics and scraped by Prometheus."""
from prometheus_client import Counter, Histogram

REQUESTS = Counter(
    "rl_requests_total", "Rate-limit decisions", ["tier", "algorithm", "decision"]
)
CHECK_LATENCY = Histogram(
    "rl_check_seconds",
    "Time spent making a rate-limit decision (includes the Redis round trip)",
    ["algorithm"],
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25),
)
REDIS_ERRORS = Counter(
    "rl_redis_errors_total", "Redis failures while checking limits", ["fail_mode"]
)
