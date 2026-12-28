import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, model_validator
from pydantic_settings import (
    BaseSettings,
    JsonConfigSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

# src/Services/AI/Retrieval.API dizinini baz al
_BASE_DIR = Path(__file__).resolve().parent.parent
_MODELS_ROOT = _BASE_DIR.parents[3] / "models"

_FLAT_ENV_OVERRIDES: tuple[tuple[str, str, str], ...] = (
    ("RETRIEVAL_PORT", "server", "port"),
    ("RETRIEVAL_DEVICE", "server", "device"),
    ("RETRIEVAL_EMBED_MODEL_ID", "embedding", "model_id"),
    ("RETRIEVAL_EMBED_MODEL_DIR", "embedding", "model_dir"),
    ("RETRIEVAL_EMBED_DTYPE", "embedding", "dtype"),
    ("RETRIEVAL_MAX_BATCH", "embedding", "max_batch"),
    ("RETRIEVAL_RERANK_MODEL_ID", "reranker", "model_id"),
    ("RETRIEVAL_RERANK_MODEL_DIR", "reranker", "model_dir"),
    ("RETRIEVAL_RERANK_MAX_LENGTH", "reranker", "max_length"),
    ("RETRIEVAL_RERANK_BATCH_SIZE", "reranker", "batch_size"),
)


def _resolve_model_dir(raw_dir: str, fallback_subdir: str) -> str:
    candidate = Path(raw_dir)
    if not candidate.is_absolute():
        candidate = (_BASE_DIR / candidate).resolve()
    if candidate.exists():
        return str(candidate)
    return str((_MODELS_ROOT / fallback_subdir).resolve())


class ServerSettings(BaseModel):
    port: int
    device: str


class EmbeddingSettings(BaseModel):
    model_id: str
    model_dir: str
    dtype: str
    max_batch: int


class RerankerSettings(BaseModel):
    model_id: str
    model_dir: str
    max_length: int
    batch_size: int


class Settings(BaseSettings):
    """Retrieval.API konfigürasyonu (tek kaynak: gruplanmış settings.json; OS env RETRIEVAL_* ile ezilebilir)."""

    server: ServerSettings
    embedding: EmbeddingSettings
    reranker: RerankerSettings

    model_config = SettingsConfigDict(
        env_prefix="RETRIEVAL_",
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
    def device(self) -> str:
        return self.server.device

    @property
    def embed_model_id(self) -> str:
        return self.embedding.model_id

    @property
    def embed_model_dir(self) -> str:
        return self.embedding.model_dir

    @property
    def embed_dtype(self) -> str:
        return self.embedding.dtype

    @property
    def max_batch(self) -> int:
        return self.embedding.max_batch

    @property
    def rerank_model_id(self) -> str:
        return self.reranker.model_id

    @property
    def rerank_model_dir(self) -> str:
        return self.reranker.model_dir

    @property
    def rerank_max_length(self) -> int:
        return self.reranker.max_length

    @property
    def rerank_batch_size(self) -> int:
        return self.reranker.batch_size

    @property
    def resolved_embed_dir(self) -> str:
        return _resolve_model_dir(self.embedding.model_dir, "embeddings")

    @property
    def resolved_rerank_dir(self) -> str:
        return _resolve_model_dir(self.reranker.model_dir, "rerankers")


settings = Settings()
