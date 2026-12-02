from __future__ import annotations

import logging
import time
from typing import Any, List

import torch
from huggingface_hub import snapshot_download
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from app.config import settings

log = logging.getLogger("retrieval.reranker")


class RerankerService:
    """Sorgu + aday ürün metinlerini Cross-Encoder ile puanlayıp yeniden sıralayan servis."""

    def __init__(self) -> None:
        self._tokenizer: Any = None
        self._model: Any = None
        self._device: str | None = None

    @property
    def is_ready(self) -> bool:
        return self._model is not None and self._tokenizer is not None

    @property
    def device(self) -> str | None:
        return self._device

    def load(self) -> None:
        """Cross-Encoder modelini yerel önbellekten yükler (OOM olursa CPU'ya düşer)."""
        target_device = settings.device
        rerank_dir = settings.resolved_rerank_dir
        log.info(
            "Cross-Encoder yükleniyor: %s | Cihaz: %s | Dizin: %s",
            settings.rerank_model_id,
            target_device,
            rerank_dir,
        )
        t0 = time.perf_counter()

        local_dir = snapshot_download(
            repo_id=settings.rerank_model_id,
            cache_dir=rerank_dir,
            local_files_only=True,
        )
        tokenizer = AutoTokenizer.from_pretrained(
            local_dir,
            trust_remote_code=True,
            local_files_only=True,
        )

        # Trendyol ESCI Cross-Encoder head'i FP32 bekler; OOM olursa CPU'ya düşer
        try:
            model = (
                AutoModelForSequenceClassification.from_pretrained(
                    local_dir,
                    trust_remote_code=True,
                    dtype=torch.float32,
                    local_files_only=True,
                )
                .to(target_device)
                .eval()
            )
        except torch.cuda.OutOfMemoryError:
            log.warning("Cross-Encoder GPU VRAM yetersiz; CPU'ya düşülüyor.")
            torch.cuda.empty_cache()
            target_device = "cpu"
            model = (
                AutoModelForSequenceClassification.from_pretrained(
                    local_dir,
                    trust_remote_code=True,
                    dtype=torch.float32,
                    local_files_only=True,
                )
                .to(target_device)
                .eval()
            )

        self._tokenizer = tokenizer
        self._model = model
        self._device = target_device
        log.info(
            "Cross-Encoder hazır! Cihaz: %s | Süre: %.2f sn",
            target_device,
            time.perf_counter() - t0,
        )

    def unload(self) -> None:
        """Modeli bellekten temizler."""
        self._tokenizer = None
        self._model = None
        self._device = None
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        log.info("Cross-Encoder bellekten boşaltıldı.")

    def rerank(self, query: str, texts: List[str], truncate: bool = True) -> List[dict[str, float | int]]:
        """(query, text) çiftlerini Cross-Encoder ile puanlayıp yüksekten düşüğe döndürür."""
        if not self._model or not self._tokenizer or not self._device:
            raise RuntimeError("Cross-Encoder henüz yüklenmedi.")

        # Gereksiz padding maliyetini azaltmak için adayları uzunluğuna göre sıralayıp batchle
        sorted_pairs = sorted(enumerate(texts), key=lambda pair: len(pair[1]))
        scored_items: list[dict[str, float | int]] = []
        batch_size = settings.rerank_batch_size

        with torch.inference_mode():
            for i in range(0, len(sorted_pairs), batch_size):
                batch = sorted_pairs[i : i + batch_size]
                batch_indices = [idx for idx, _ in batch]
                batch_docs = [doc for _, doc in batch]

                inputs = self._tokenizer(
                    [query] * len(batch_docs),
                    batch_docs,
                    padding=True,
                    truncation=truncate,
                    max_length=settings.rerank_max_length,
                    return_tensors="pt",
                ).to(self._device)

                logits = self._model(**inputs).logits.float()
                if logits.ndim == 2 and logits.shape[-1] == 4:
                    probs = torch.softmax(logits, dim=-1)
                    batch_scores = (probs[:, 3] + 0.35 * probs[:, 2]).cpu().tolist()
                else:
                    batch_scores = torch.sigmoid(logits.view(-1)).cpu().tolist()

                for orig_idx, score in zip(batch_indices, batch_scores):
                    scored_items.append({"index": orig_idx, "score": round(float(score), 6)})

        scored_items.sort(key=lambda item: item["score"], reverse=True)
        return scored_items


reranker_service = RerankerService()

