import logging
import time
from typing import List

import torch
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import RedirectResponse

from app.config import settings
from app.schemas import EmbedRequest, HealthResponse, InfoResponse, RerankItem, RerankRequest
from app.services import embedder_service, reranker_service

log = logging.getLogger("retrieval.endpoints")

router = APIRouter()


@router.get("/", include_in_schema=False)
def root():
    """Aspire Dashboard'dan linke tıklandığında doğrudan Swagger UI'yı açar."""
    return RedirectResponse(url="/docs")


@router.post(
    "/embed",
    response_model=List[List[float]],
    summary="Metinleri Vektöre Dönüştür",
    description="Tek metin veya metin listesini 768 boyutlu birim vektörlere dönüştürür.",
)
def embed(request: EmbedRequest) -> List[List[float]]:
    if not embedder_service.is_ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Bi-Encoder henüz hazır değil veya yükleniyor.",
        )

    texts = [request.inputs] if isinstance(request.inputs, str) else request.inputs
    if not texts:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="'inputs' boş olamaz.",
        )

    if len(texts) > settings.max_batch:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Tek seferde en fazla {settings.max_batch} metin gönderilebilir.",
        )

    t0 = time.perf_counter()
    try:
        vectors = embedder_service.encode(texts, normalize=request.normalize)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        log.info("POST /embed | count=%d | elapsed_ms=%.1f", len(texts), elapsed_ms)
        return vectors
    except Exception as exc:
        log.error("Vektör üretim hatası: %s", exc, exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.post(
    "/rerank",
    response_model=List[RerankItem],
    summary="Cross-Encoder İle Yeniden Sırala",
    description="Sorgu ve aday ürün metinlerini puanlayarak yüksekten düşüğe index + score listesi döner.",
)
def rerank(request: RerankRequest) -> List[RerankItem]:
    if not reranker_service.is_ready:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cross-Encoder henüz hazır değil veya yükleniyor.",
        )

    t0 = time.perf_counter()
    try:
        ranked = reranker_service.rerank(
            query=request.query,
            texts=request.texts,
            truncate=request.truncate,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        log.info(
            'POST /rerank | query="%s" | docs=%d | elapsed_ms=%.1f | top1_score=%.4f',
            request.query,
            len(request.texts),
            elapsed_ms,
            ranked[0]["score"] if ranked else 0.0,
        )
        return [RerankItem(**item) for item in ranked]
    except Exception as exc:
        log.error("Reranking hatası: %s", exc, exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Sağlık Kontrolü",
    description="Bi-Encoder ve Cross-Encoder modelleri bellekte hazırsa 200 döner.",
)
def health() -> HealthResponse:
    if not (embedder_service.is_ready and reranker_service.is_ready):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Modeller henüz hazır değil.",
        )
    return HealthResponse(status="ok")


@router.get(
    "/info",
    response_model=InfoResponse,
    summary="Model ve Cihaz Bilgisi",
    description="Aktif Bi-Encoder / Cross-Encoder modelleri ve GPU/CPU bilgilerini döner.",
)
def info() -> InfoResponse:
    return InfoResponse(
        embed_model_id=settings.embed_model_id,
        rerank_model_id=settings.rerank_model_id,
        dimension=embedder_service.dimension,
        device=settings.device,
        embed_device=embedder_service.device,
        rerank_device=reranker_service.device,
        embed_dtype=settings.embed_dtype,
        max_seq_length=embedder_service.max_seq_length,
        max_batch=settings.max_batch,
        gpu=torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
    )

