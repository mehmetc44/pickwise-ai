from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

_BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Assistant.API servisi konfigürasyon sınıfı (.env dosyasından okur)."""

    port: int = 8010
    catalog_api_url: str = "http://localhost:5205"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_api_key: str = ""
    model_name: str = "openai/gpt-4o-mini"

    model_config = SettingsConfigDict(
        env_file=str(_BASE_DIR / ".env"),
        env_prefix="ASSISTANT_",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()

