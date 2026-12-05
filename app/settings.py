from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RL_", env_file=".env", extra="ignore")

    redis_url: str = "redis://localhost:6379/0"
    fail_mode: str = "open"          # "open" = allow if Redis is down, "closed" = block
    admin_token: str = "change-me"
    rules_cache_ttl: float = 5.0     # seconds to cache rules in memory
    redis_timeout: float = 0.2       # never let a slow Redis make your API slow


settings = Settings()