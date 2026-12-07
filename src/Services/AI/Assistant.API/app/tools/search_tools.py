import asyncio
import httpx
from langchain_core.tools import tool
from app.config import settings
from app.helpers.product_formatter import compact_product

# Limit concurrent GPU-heavy hybrid search requests to prevent VRAM contention & timeouts
_SEARCH_SEMAPHORE = asyncio.Semaphore(2)


@tool
async def search_products(query: str) -> dict:
    """Katalogda doğal dil + hibrit arama (Bi-Encoder + Türkçe FTS + Cross-Encoder Reranker) ile ürün arar.

    Kullanıcı ürün aradığında, tavsiye veya hediye önerisi istediğinde çağır.
    Args:
        query: Kullanıcının aradığı ürün, cinsiyet, renk, beden, fiyat veya kullanım amacını içeren net Türkçe arama metni
               (örn. "erkek siyah kışlık bot", "kadın günlük elbise 1500 TL altı").
    """
    payload = {
        "query": query,
        "limit": settings.search_limit,
        "rerankTopN": settings.search_rerank_top_n,
    }

    async with _SEARCH_SEMAPHORE:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{settings.catalog_api_url}/products/search",
                json=payload,
            )
            response.raise_for_status()
            raw_products = response.json()

    products = [compact_product(p) for p in raw_products]
    return {"count": len(products), "products": products}