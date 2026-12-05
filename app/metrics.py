from prometheus_client import Counter, Histogram

REQUESTS = Counter("rl_requests_total", "Rate-limit decisions", ["tier", "algorithm", "decision"])
CHECK_LATENCY = Histogram(
    "rl_check_seconds", "Time to make a decision", ["algorithm"],
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25),
)
REDIS_ERRORS = Counter("rl_redis_errors_total", "Redis failures", ["fail_mode"])
