import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, model_validator
from pydantic_settings import (
    BaseSettings,
    JsonConfigSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

_BASE_DIR = Path(__file__).resolve().parent.parent
_APPHOST_ENV = _BASE_DIR.parents[2] / "Aspire" / "eShop.AppHost" / ".env"

# Standalone fallback: load centralized AppHost .env without overriding Aspire/OS env vars
load_dotenv(_APPHOST_ENV, override=False)

_FLAT_ENV_OVERRIDES: tuple[tuple[str, str, str], ...] = (
    ("ASSISTANT_PORT", "server", "port"),
    ("ASSISTANT_CATALOG_API_URL", "services", "catalog_api_url"),
    ("ASSISTANT_LLM_GATEWAY_URL", "services", "llm_gateway_url"),
    ("ASSISTANT_DEFAULT_MODEL", "llm", "default_model"),
    ("ASSISTANT_MAX_HISTORY_MESSAGES", "llm", "max_history_messages"),
    ("ASSISTANT_SEARCH_LIMIT", "search", "limit"),
    ("ASSISTANT_SEARCH_RERANK_TOP_N", "search", "rerank_top_n"),
    ("ASSISTANT_VISION_MAX_IMAGE_SIZE", "vision", "max_image_size"),
    ("ASSISTANT_VISION_JPEG_QUALITY", "vision", "jpeg_quality"),
    ("LANGCHAIN_TRACING_V2", "langchain", "tracing_v2"),
    ("LANGCHAIN_PROJECT", "langchain", "project"),
    ("LANGCHAIN_ENDPOINT", "langchain", "endpoint"),
    ("LANGCHAIN_API_KEY", "langchain", "api_key"),
)


class ServerSettings(BaseModel):
    port: int


class ServicesSettings(BaseModel):
    catalog_api_url: str
    llm_gateway_url: str


class LlmSettings(BaseModel):
    default_model: str
    max_history_messages: int


class SearchSettings(BaseModel):
    limit: int
    rerank_top_n: int


class VisionSettings(BaseModel):
    max_image_size: int
    jpeg_quality: int


class LangChainSettings(BaseModel):
    tracing_v2: bool
    project: str
    endpoint: str
    api_key: str


class Settings(BaseSettings):
    """Assistant.API konfigürasyonu (tek kaynak: gruplanmış settings.json; secretlar .env / OS env üzerinden)."""

    server: ServerSettings
    services: ServicesSettings
    llm: LlmSettings
    search: SearchSettings
    vision: VisionSettings
    langchain: LangChainSettings

    model_config = SettingsConfigDict(
        env_prefix="ASSISTANT_",
        env_nested_delimiter="__",
        json_file=str(_BASE_DIR / "settings.json"),
        json_file_encoding="utf-8",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            JsonConfigSettingsSource(settings_cls),
            file_secret_settings,
        )

    @model_validator(mode="before")
    @classmethod
    def _apply_flat_env_overrides(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        merged = dict(data)
        for env_key, section, field in _FLAT_ENV_OVERRIDES:
            if env_key in os.environ:
                sec_dict = dict(merged.get(section) or {})
                sec_dict[field] = os.environ[env_key]
                merged[section] = sec_dict
        return merged

    @property
    def port(self) -> int:
        return self.server.port

    @property
    def catalog_api_url(self) -> str:
        return self.services.catalog_api_url

    @property
    def llm_gateway_url(self) -> str:
        return self.services.llm_gateway_url

    @property
    def default_model(self) -> str:
        return self.llm.default_model

    @property
    def max_history_messages(self) -> int:
        return self.llm.max_history_messages

    @property
    def search_limit(self) -> int:
        return self.search.limit

    @property
    def search_rerank_top_n(self) -> int:
        return self.search.rerank_top_n

    @property
    def vision_max_image_size(self) -> int:
        return self.vision.max_image_size

    @property
    def vision_jpeg_quality(self) -> int:
        return self.vision.jpeg_quality


settings = Settings()

os.environ.setdefault("LANGCHAIN_TRACING_V2", "true" if settings.langchain.tracing_v2 else "false")
os.environ.setdefault("LANGCHAIN_PROJECT", settings.langchain.project)
os.environ.setdefault("LANGCHAIN_ENDPOINT", settings.langchain.endpoint)
if settings.langchain.api_key:
    os.environ.setdefault("LANGCHAIN_API_KEY", settings.langchain.api_key)
