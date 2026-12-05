"""Configuration, read from environment variables (12-factor style)."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RL_", env_file=".env", extra="ignore")

    redis_url: str = "redis://localhost:6379/0"
    # What to do if Redis is unreachable: "open" = allow traffic, "closed" = block it.
    fail_mode: str = "open"
    # Token required to call /admin/* endpoints. CHANGE THIS in real deployments.
    admin_token: str = "change-me"
    # How long (seconds) a replica caches rules locally before re-reading Redis.
    rules_cache_ttl: float = 5.0
    # Timeout for each Redis call; a slow Redis must not make your API slow.
    redis_timeout: float = 0.2


settings = Settings()
