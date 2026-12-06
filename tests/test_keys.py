import pytest

from distributed_rate_limiter import ConfigError
from distributed_rate_limiter.keys import ClientIP, header_key, parse_key_spec


def scope(peer="8.8.8.8", headers=None):
    return {"client": (peer, 1234), "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]}


def test_untrusted_peer_ignores_forwarded_header():
    assert ClientIP(["10.0.0.0/8"])(scope("8.8.8.8", {"X-Forwarded-For": "1.1.1.1"})) == "8.8.8.8"


def test_trusted_proxy_uses_forwarded_client():
    assert ClientIP(["10.0.0.0/8"])(scope("10.0.0.1", {"X-Forwarded-For": "1.1.1.1"})) == "1.1.1.1"


def test_chain_skips_trusted_hops_and_spoofed_prefix():
    forwarded = {"X-Forwarded-For": "6.6.6.6, 1.1.1.1, 10.0.0.2"}
    assert ClientIP(["10.0.0.0/8"])(scope("10.0.0.1", forwarded)) == "1.1.1.1"


def test_malformed_forwarded_header_falls_back_to_peer():
    assert ClientIP(["10.0.0.0/8"])(scope("10.0.0.1", {"X-Forwarded-For": "not-an-ip"})) == "10.0.0.1"


def test_ipv6_addresses_share_a_64_bucket():
    resolve = ClientIP()
    assert resolve(scope("2001:db8::1")) == resolve(scope("2001:db8::2"))
    assert resolve(scope("2001:db8::1")) != resolve(scope("2001:db9::1"))


def test_header_key_is_hashed_and_bounded():
    key = header_key("X-Api-Key")
    assert key(scope()) is None
    assert len(key(scope(headers={"X-Api-Key": "a" * 5000}))) < 80


def test_unknown_spec_is_rejected():
    with pytest.raises(ConfigError):
        parse_key_spec("cookie:id", ClientIP())
