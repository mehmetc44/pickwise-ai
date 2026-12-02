import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.endpoints import router
from app.services import embedder_service, reranker_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Başlangıçta iki modeli sırayla GPU/CPU'ya yükle
    embedder_service.load()
    reranker_service.load()
    yield
    # Kapanışta VRAM'i temizle
    reranker_service.unload()
    embedder_service.unload()


app = FastAPI(
    title="Retrieval.API",
    description="TEI-Uyumlu Bi-Encoder Embedding & Cross-Encoder Reranking Servisi",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(router)
