import pytest

from distributed_rate_limiter import ConfigError, Rate


@pytest.mark.parametrize(
    ("text", "limit", "window"),
    [("100/min", 100, 60_000), ("10/s", 10, 1_000), ("5/30s", 5, 30_000), ("1000/hour", 1000, 3_600_000), ("3/2m", 3, 120_000)],
)
def test_parse(text, limit, window):
    rate = Rate.parse(text)
    assert (rate.limit, rate.window_ms) == (limit, window)


@pytest.mark.parametrize("text", ["", "100", "100/", "/min", "abc/min", "10/fortnight", "0/min", "-5/min"])
def test_parse_rejects_invalid(text):
    with pytest.raises(ConfigError):
        Rate.parse(text)
