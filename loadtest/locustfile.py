"""
Load test.  Run (UI at http://localhost:8089):
    locust -f loadtest/locustfile.py --host http://localhost:8080
Headless example (200 users, 60 s):
    locust -f loadtest/locustfile.py --host http://localhost:8080 \
           --headless -u 200 -r 50 -t 60s --csv results

Both 200 and 429 count as "success": a 429 is the limiter doing its job.
What to record for your README/resume: requests/sec, p50/p95/p99 latency, % blocked.
"""
import os
import random

import requests
from locust import HttpUser, between, events, task

ADMIN_TOKEN = os.getenv("RL_ADMIN_TOKEN", "change-me")
N_KEYS = 500


@events.test_start.add_listener
def configure_rules(environment, **_):
    """Give the 'free' tier a token bucket so each simulated key gets bursts + steady rate."""
    host = environment.host
    r = requests.put(
        f"{host}/admin/rules/free",
        json={"algorithm": "token_bucket", "limit": 20, "refill_per_sec": 10},
        headers={"X-Admin-Token": ADMIN_TOKEN},
        timeout=5,
    )
    print("configured free tier ->", r.status_code)


class ApiUser(HttpUser):
    wait_time = between(0.01, 0.05)

    def on_start(self):
        self.key = f"loadtest-key-{random.randint(1, N_KEYS)}"   # unknown keys -> 'free' tier

    @task
    def hit_api(self):
        with self.client.get(
            "/api/hello", headers={"X-API-Key": self.key}, catch_response=True, name="/api/hello"
        ) as resp:
            if resp.status_code in (200, 429):
                resp.success()
            else:
                resp.failure(f"unexpected {resp.status_code}")
