import os
from pathlib import Path

import torch
from pydantic_settings import BaseSettings, SettingsConfigDict

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

# src/Services/AI/Retrieval.API dizinini baz al
_BASE_DIR = Path(__file__).resolve().parent.parent
_SHARED_AI_MODELS = _BASE_DIR.parents[3] / "shared" / "ai-models"


def _resolve_model_dir(raw_dir: str, fallback_subdir: str) -> str:
    candidate = Path(raw_dir)
    if not candidate.is_absolute():
        candidate = (_BASE_DIR / candidate).resolve()
    if candidate.exists():
        return str(candidate)
    return str((_SHARED_AI_MODELS / fallback_subdir).resolve())


class Settings(BaseSettings):
    """Retrieval.API servisi konfigürasyon sınıfı (.env dosyasından okur)."""

    port: int = 8000
    embed_model_id: str = "Trendyol/TY-ecomm-embed-multilingual-base-v1.2.0"
    embed_model_dir: str = str(_SHARED_AI_MODELS / "embeddings")
    rerank_model_id: str = "Trendyol/TY-ecomm-asure-relevance"
    rerank_model_dir: str = str(_SHARED_AI_MODELS / "rerankers")
    device: str = "cuda" if torch.cuda.is_available() else "cpu"
    embed_dtype: str = "float16" if torch.cuda.is_available() else "float32"
    max_batch: int = 64
    rerank_max_length: int = 384
    rerank_batch_size: int = 32

    model_config = SettingsConfigDict(
        env_file=str(_BASE_DIR / ".env"),
        env_prefix="RETRIEVAL_",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def resolved_embed_dir(self) -> str:
        return _resolve_model_dir(self.embed_model_dir, "embeddings")

    @property
    def resolved_rerank_dir(self) -> str:
        return _resolve_model_dir(self.rerank_model_dir, "rerankers")


settings = Settings()
