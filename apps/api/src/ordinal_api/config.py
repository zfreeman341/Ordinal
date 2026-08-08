from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables."""

    app_name: str = "Ordinal API"
    api_prefix: str = "/api"
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'data' / 'ordinal.db'}"
    cors_origins: tuple[str, ...] = ("http://localhost:5173",)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="ORDINAL_",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
