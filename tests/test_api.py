ADMIN = {"X-Admin-Token": "test-token"}


async def test_anonymous_limited_with_headers(api):
    h = {"X-Real-IP": "1.2.3.4"}
    codes = [(await api.get("/api/hello", headers=h)).status_code for _ in range(22)]
    assert codes == [200] * 20 + [429, 429]
    blocked = await api.get("/api/hello", headers=h)
    assert int(blocked.headers["Retry-After"]) >= 1


async def test_fake_api_keys_do_not_bypass_limit(api):
    h = {"X-Real-IP": "2.2.2.2"}
    codes = []
    for i in range(25):
        h["X-API-Key"] = f"made-up-{i}"          # new fake key every time
        codes.append((await api.get("/api/hello", headers=h)).status_code)
    assert codes.count(429) == 5                  # still limited per IP


async def test_registered_key_gets_its_tier_and_rule_changes_apply(api):
    await api.put("/admin/keys", params={"api_key": "k1", "tier": "free"}, headers=ADMIN)
    r = await api.put("/admin/rules/free", headers=ADMIN,
                      json={"algorithm": "fixed_window", "limit": 2, "window_seconds": 60})
    assert r.status_code == 200
    codes = [(await api.get("/api/hello", headers={"X-API-Key": "k1"})).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_changing_algorithm_on_live_keys_does_not_break(api):
    await api.put("/admin/keys", params={"api_key": "k2", "tier": "free"}, headers=ADMIN)
    await api.get("/api/hello", headers={"X-API-Key": "k2"})      # creates sliding-window data
    await api.put("/admin/rules/free", headers=ADMIN,
                  json={"algorithm": "token_bucket", "limit": 1, "refill_per_sec": 0.001})
    codes = [(await api.get("/api/hello", headers={"X-API-Key": "k2"})).status_code
             for _ in range(2)]
    assert codes == [200, 429]                                     # limit still enforced


async def test_admin_requires_token(api):
    r = await api.put("/admin/rules/free", json={"algorithm": "token_bucket"})
    assert r.status_code == 401