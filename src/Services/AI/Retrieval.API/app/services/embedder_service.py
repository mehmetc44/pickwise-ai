from __future__ import annotations

import logging
import time
from typing import List

import numpy as np
import torch
from sentence_transformers import SentenceTransformer

from app.config import settings

log = logging.getLogger("retrieval.embedder")


class EmbedderService:
    """Metinlerden 768 boyutlu semantik vektör (embedding) üreten servis."""

    def __init__(self) -> None:
        self._model: SentenceTransformer | None = None
        self._device: str | None = None
        self._dimension: int | None = None

    @property
    def is_ready(self) -> bool:
        return self._model is not None

    @property
    def dimension(self) -> int | None:
        return self._dimension

    @property
    def device(self) -> str | None:
        return self._device

    @property
    def max_seq_length(self) -> int | None:
        return getattr(self._model, "max_seq_length", None) if self._model else None

    def load(self) -> None:
        """Bi-Encoder modelini yerel önbellekten GPU/CPU üzerine yükler."""
        target_device = settings.device
        embed_dir = settings.resolved_embed_dir
        log.info(
            "Bi-Encoder yükleniyor: %s | Cihaz: %s | Dtype: %s | Dizin: %s",
            settings.embed_model_id,
            target_device,
            settings.embed_dtype,
            embed_dir,
        )
        t0 = time.perf_counter()

        try:
            model = SentenceTransformer(
                settings.embed_model_id,
                cache_folder=embed_dir,
                device=target_device,
                trust_remote_code=True,
            )
            if settings.embed_dtype == "float16" and target_device == "cuda":
                model.half()
        except torch.cuda.OutOfMemoryError:
            log.warning("Bi-Encoder GPU VRAM yetersiz; CPU'ya düşülüyor.")
            torch.cuda.empty_cache()
            target_device = "cpu"
            model = SentenceTransformer(
                settings.embed_model_id,
                cache_folder=embed_dir,
                device=target_device,
                trust_remote_code=True,
            )

        model.eval()
        self._model = model
        self._device = target_device
        get_dim = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
        self._dimension = get_dim()
        log.info(
            "Bi-Encoder hazır! Boyut: %d | Cihaz: %s | Süre: %.2f sn",
            self._dimension,
            target_device,
            time.perf_counter() - t0,
        )

    def unload(self) -> None:
        """Modeli bellekten temizler."""
        self._model = None
        self._device = None
        self._dimension = None
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        log.info("Bi-Encoder bellekten boşaltıldı.")

    def encode(self, texts: List[str], normalize: bool = True) -> List[List[float]]:
        """Metin listesini L2-normalize float32 vektör matrisine dönüştürür."""
        if not self._model:
            raise RuntimeError("Bi-Encoder henüz yüklenmedi.")

        with torch.inference_mode():
            vectors: np.ndarray = self._model.encode(
                texts,
                batch_size=settings.max_batch,
                normalize_embeddings=normalize,
                convert_to_numpy=True,
            )

        if not (vectors == vectors).all():
            raise ValueError("Model NaN üretti! RETRIEVAL_EMBED_DTYPE=float32 olarak deneyin.")

        return vectors.astype("float32").tolist()


embedder_service = EmbedderService()

