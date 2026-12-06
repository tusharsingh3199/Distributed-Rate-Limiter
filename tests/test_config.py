import pytest

from distributed_rate_limiter import ConfigError
from distributed_rate_limiter.config import load_config

VALID = """
redis:
  url: ${DRL_TEST_URL:-redis://localhost:6379/0}
prefix: demo
on_error: allow
trusted_proxies: ["10.0.0.0/8"]
limits:
  login: {algorithm: sliding_window_counter, rate: 5/min, on_error: deny}
  api: {algorithm: gcra, rate: 100/min, burst: 20}
rules:
  - name: login
    match: {path: /login, methods: [POST]}
    checks:
      - {limit: login, key: ip}
  - name: api
    match: {path: "/api/*"}
    checks:
      - {limit: api, key: "header:X-API-Key", required: true}
      - {limit: api, key: ip}
"""


def write(tmp_path, text):
    path = tmp_path / "rules.yaml"
    path.write_text(text)
    return path


def test_loads_valid_config(tmp_path, monkeypatch):
    monkeypatch.setenv("DRL_TEST_URL", "redis://cache:6380/2")
    config = load_config(write(tmp_path, VALID))
    assert (config.redis_url, config.prefix) == ("redis://cache:6380/2", "demo")
    assert config.limits["login"].on_error == "deny" and config.limits["api"].algorithm.capacity == 20
    assert [r.name for r in config.rules] == ["login", "api"]


def test_env_default_is_used(tmp_path, monkeypatch):
    monkeypatch.delenv("DRL_TEST_URL", raising=False)
    assert load_config(write(tmp_path, VALID)).redis_url == "redis://localhost:6379/0"


def test_missing_env_var_is_an_error(tmp_path, monkeypatch):
    monkeypatch.delenv("DRL_NOT_SET_ANYWHERE", raising=False)
    with pytest.raises(ConfigError, match="DRL_NOT_SET_ANYWHERE"):
        load_config(write(tmp_path, "redis:\n  url: ${DRL_NOT_SET_ANYWHERE}\n"))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("algorithm: gcra", "algorithm: nope", "algorithm"),
        ("rate: 5/min", "rate: fast", "invalid rate"),
        ("{limit: login, key: ip}", "{limit: ghost, key: ip}", "ghost"),
        ("key: ip}", "key: cookie}", "unknown key spec"),
        ("burst: 20", "burst: lots", "burst"),
        ("prefix: demo", "prefix: demo\nextra: 1", "unknown keys"),
    ],
)
def test_invalid_configs_are_rejected(tmp_path, old, new, message):
    with pytest.raises(ConfigError, match=message):
        load_config(write(tmp_path, VALID.replace(old, new)))


def test_example_config_is_valid():
    config = load_config("examples/rules.yaml")
    assert set(config.limits) == {"per_ip", "per_key", "global", "login"} and len(config.rules) == 2
