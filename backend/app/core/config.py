from functools import lru_cache

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    app_name: str = "Catalyst"
    api_url: str = "http://localhost:8000"
    web_url: str = "http://localhost:3000"
    secret_key: str = "dev-secret-key-do-not-use-in-production"
    encryption_key: str = ""

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "catalyst"
    postgres_user: str = "catalyst"
    postgres_password: str = "catalyst"

    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 14
    login_max_attempts: int = 5
    login_lockout_minutes: int = 15

    cors_origins: str = "http://localhost:3000"
    rate_limit_per_minute: int = 240
    max_upload_mb: int = 512

    storage_dir: str = "/data/storage"

    shopify_api_version: str = "2025-04"
    shopify_webhook_secret: str = ""

    default_ai_base_url: str = "http://localhost:11434/v1"
    default_ai_model: str = "llama3.1:8b"
    huggingface_api_token: str = ""

    log_level: str = "INFO"
    sentry_dsn: str = ""
    metrics_enabled: bool = True

    @computed_field
    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @computed_field
    @property
    def async_database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @computed_field
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
