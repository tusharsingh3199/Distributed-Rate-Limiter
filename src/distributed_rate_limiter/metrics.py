from collections.abc import Sequence

from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, Counter, Histogram, generate_latest

from distributed_rate_limiter.core import Decision
from distributed_rate_limiter.limiter import Limit

BUCKETS = (0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 1.0)


class PrometheusObserver:
    def __init__(self, registry: CollectorRegistry = REGISTRY, namespace: str = "drl") -> None:
        self._decisions = Counter(
            f"{namespace}_decisions_total", "Rate limit decisions", ["limit", "algorithm", "outcome"], registry=registry
        )
        self._latency = Histogram(
            f"{namespace}_check_duration_seconds", "Rate limit check latency", ["source"], buckets=BUCKETS, registry=registry
        )

    def record(self, decision: Decision, limits: Sequence[Limit], elapsed_s: float) -> None:
        algorithm = next((lim.algorithm.name for lim in limits if lim.name == decision.limit_name), "unknown")
        outcome = decision.source if decision.degraded else ("allowed" if decision.allowed else "denied")
        self._decisions.labels(decision.limit_name, algorithm, outcome).inc()
        self._latency.labels(decision.source).observe(elapsed_s)


def render(registry: CollectorRegistry = REGISTRY) -> tuple[bytes, str]:
    return generate_latest(registry), CONTENT_TYPE_LATEST
