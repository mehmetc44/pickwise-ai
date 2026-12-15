import asyncio
import logging
import httpx
from langchain_core.tools import tool
from app.config import settings
from app.helpers.product_formatter import compact_product

logger = logging.getLogger("uvicorn.error")

# Limit concurrent GPU-heavy hybrid search requests to prevent VRAM contention & timeouts
_SEARCH_SEMAPHORE = asyncio.Semaphore(2)


async def _post_search(payload: dict) -> list[dict]:
    """Execute a hybrid search request against Catalog.API under concurrency guard."""
    async with _SEARCH_SEMAPHORE:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{settings.catalog_api_url}/products/search",
                json=payload,
            )
            response.raise_for_status()
            return response.json()


@tool
async def search_products(query: str, colors: list[str] | None = None) -> dict:
    """Katalogda doğal dil + hibrit arama (Bi-Encoder + Türkçe FTS + Cross-Encoder Reranker) ve opsiyonel çoklu renk SQL filtresiyle ürün arar.

    Kullanıcı ürün aradığında, tavsiye veya hediye önerisi istediğinde çağır.
    Args:
        query: Kullanıcının aradığı ürün, cinsiyet, beden, fiyat veya kullanım amacını içeren net Türkçe arama metni
               (örn. "erkek siyah kışlık bot", "kadın günlük elbise 1500 TL altı").
        colors: Renk filtresi isteniyorsa, yalnızca `[Katalogdaki Mevcut Renkler]` listesinden öncelik sırasıyla
                seçilen tam renk ve en yakın 1–2 ton adı (ilk renk öncelikli varyant olur). Renk belirtilmemişse None bırak.
    """
    clean_colors = [c.strip() for c in (colors or []) if c and c.strip()]

    base_payload: dict = {
        "query": query,
        "limit": settings.search_limit,
        "rerankTopN": settings.search_rerank_top_n,
    }

    try:
        if clean_colors:
            filtered_payload = {**base_payload, "colors": clean_colors}
            raw_products = await _post_search(filtered_payload)
            if raw_products:
                products = [compact_product(p) for p in raw_products]
                return {"count": len(products), "products": products}

            # Auto-relax color filter once when strict SQL color matching returns 0 items
            raw_products = await _post_search(base_payload)
            products = [compact_product(p) for p in raw_products]
            return {
                "count": len(products),
                "products": products,
                "color_filter_relaxed": True,
            }

        raw_products = await _post_search(base_payload)
        products = [compact_product(p) for p in raw_products]
        return {"count": len(products), "products": products}
    except httpx.TimeoutException:
        logger.warning("Catalog.API search timed out | query=%r", query)
        return {
            "count": 0,
            "products": [],
            "error": "Katalog arama servisi zaman aşımına uğradı. Kullanıcıya biraz sonra tekrar denemesini söyle.",
        }
    except httpx.HTTPError as exc:
        logger.warning("Catalog.API search failed | query=%r | error=%s", query, exc)
        return {
            "count": 0,
            "products": [],
            "error": "Katalog servisine şu an ulaşılamıyor. Kullanıcıya geçici bir bağlantı sorunu olduğunu bildir.",
        }